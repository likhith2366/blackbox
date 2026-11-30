"""checkout-svc: the shop API: product catalog, carts, orders (charged through payment-svc),
and problem reports from the web shop."""
from __future__ import annotations

import argparse
import os
import re
import threading
import time
import traceback
from collections import deque
from urllib.parse import parse_qs, urlsplit

from libs.httpclient import ClientConnectionError, ClientTimeout, ServiceClient
from libs.telemetry import Logger, Metrics, Tracer
from libs.web import JsonHandler, Service, load_config, read_build_info
from services.checkout.cart import CartError, CartStore, products

NAME = "checkout-svc"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAX_NOTE_CHARS = 400
MAX_CLIENT_ERROR_CHARS = 500
CART_PATH = re.compile(r"^/cart/(\d+)(?:/items/([\w-]+))?$")
CARTS = CartStore()
HISTORY_PATH = re.compile(r"^/customers/(\d+)/orders$")
ORDER_HISTORY: dict[str, deque] = {}          # customer -> recent completed orders (newest last)
_history_lock = threading.Lock()

_inflight = 0
_inflight_lock = threading.Lock()


class Handler(JsonHandler):
    def do_GET(self):
        if self.handle_admin():
            return
        url = urlsplit(self.path)
        m = CART_PATH.match(url.path)
        h = HISTORY_PATH.match(url.path)
        if url.path == "/products":
            q = (parse_qs(url.query).get("q") or [""])[0].strip().lower()
            self._cart_route("GET /products",
                             lambda: (200, {"products": [p for p in products() if q in p["name"].lower()]}))
        elif h:
            self._cart_route("GET /customers/{customer}/orders", lambda: (200, order_history(h.group(1))))
        elif m and not m.group(2):
            self._cart_route("GET /cart/{customer}", lambda: (200, CARTS.view(m.group(1))))
        else:
            self.send_json(404, {"error": "not found"})

    def do_PUT(self):
        m = CART_PATH.match(self.path)
        if not m or not m.group(2):
            self.send_json(404, {"error": "not found"})
            return

        def put():
            body = self.read_json()
            qty = body.get("qty")
            if body.get("__invalid__") or not isinstance(qty, int):
                raise CartError("qty must be a whole number")
            return 200, CARTS.set_qty(m.group(1), m.group(2), qty)
        self._cart_route("PUT /cart/{customer}/items/{sku}", put)

    def do_DELETE(self):
        m = CART_PATH.match(self.path)
        if not m or not m.group(2):
            self.send_json(404, {"error": "not found"})
            return
        self._cart_route("DELETE /cart/{customer}/items/{sku}",
                         lambda: (200, CARTS.remove(m.group(1), m.group(2))))

    def _cart_route(self, route: str, fn) -> None:
        """Catalog and cart requests: traced, counted in the cart_* metrics, failures logged."""
        t0 = time.time()
        status = 500
        try:
            with TRACER.span(route, kind="server", traceparent=self.headers.get("traceparent"),
                             attributes={"http.route": route}) as sp:
                try:
                    status, payload = fn()
                except CartError as exc:
                    status, payload = 400, {"error": str(exc)}
                except Exception as exc:
                    frame = traceback.extract_tb(exc.__traceback__)[-1]
                    LOG.error(f"unhandled error in {route}: {type(exc).__name__}: {exc}", path=self.path,
                              where=f"{os.path.relpath(frame.filename, ROOT)}:{frame.lineno} in {frame.name}")
                    status, payload = 500, {"error": "internal error"}
                sp.set("http.status_code", status)
                if status >= 500:
                    sp.fail(f"HTTP {status}")
                self.send_json(status, payload)
        finally:
            METRICS.inc("cart_requests")
            if status >= 500:
                METRICS.inc("cart_errors")
            METRICS.observe("cart_latency_ms", (time.time() - t0) * 1000.0)

    def _client_error(self) -> None:
        """The web shop reports problems a customer ran into (failed calls, broken pages)."""
        body = self.read_json()
        if body.get("__invalid__"):
            self.send_json(400, {"error": "invalid report"})
            return
        fields = {k: str(body[k])[:MAX_CLIENT_ERROR_CHARS] for k in ("page", "action", "detail") if body.get(k)}
        if body.get("customer_id") is not None:
            fields["customer_id"] = str(body["customer_id"])[:20]
        message = str(body.get("message") or "unknown")[:MAX_CLIENT_ERROR_CHARS]
        LOG.error(f"client error: {message}", source="web", **fields)
        METRICS.inc("client_errors")
        self.send_json(202, {"status": "recorded"})

    def do_POST(self):
        if self.handle_admin():
            return
        if self.path == "/client-errors":
            self._client_error()
            return
        if self.path != "/orders":
            self.send_json(404, {"error": "not found"})
            return
        global _inflight
        with _inflight_lock:
            _inflight += 1
        t0 = time.time()
        status = 500
        try:
            with TRACER.span("POST /orders", kind="server",
                             traceparent=self.headers.get("traceparent"),
                             attributes={"http.route": "/orders"}) as sp:
                status = self._create_order(sp)
                sp.set("http.status_code", status)
                if status >= 500:
                    sp.fail(f"HTTP {status}")
        finally:
            with _inflight_lock:
                _inflight -= 1
            METRICS.inc("requests")
            if status >= 500:
                METRICS.inc("errors")
            METRICS.observe("latency_ms", (time.time() - t0) * 1000.0)

    def _create_order(self, sp) -> int:
        order = self.read_json()
        required = ("order_id", "customer_id", "item", "qty", "amount")
        if order.get("__invalid__") or any(k not in order for k in required):
            LOG.warning("rejected order: invalid payload")
            self.send_json(400, {"error": "invalid order"})
            return 400
        sp.set("order.id", order["order_id"])
        fields = dict(order_id=order["order_id"], customer_id=order["customer_id"],
                      amount=order["amount"], item=order["item"])
        note = str(order.get("note") or "")[:MAX_NOTE_CHARS]
        if note:
            fields["note"] = note
        LOG.info("order received", **fields)
        charge = {"order_id": order["order_id"], "customer_id": order["customer_id"],
                  "amount": order["amount"], "currency": order.get("currency", "USD")}
        try:
            resp = PAYMENT.post_json("/charge", charge)
        except ClientTimeout as exc:
            LOG.error(f"payment call timed out after {PAYMENT.timeout_ms}ms",
                      order_id=order["order_id"], attempts=exc.attempts)
            self.send_json(504, {"error": "payment timeout"})
            return 504
        except ClientConnectionError as exc:
            LOG.error("payment call failed: connection error", order_id=order["order_id"],
                      attempts=exc.attempts, detail=str(exc)[:200])
            self.send_json(502, {"error": "payment unavailable"})
            return 502
        if resp.status >= 500:
            LOG.error(f"payment service returned HTTP {resp.status}", order_id=order["order_id"],
                      attempts=resp.attempts, body=resp.body.decode("utf-8", "replace")[:200])
            self.send_json(502, {"error": "payment failed"})
            return 502
        if resp.status >= 400:
            LOG.error(f"payment service rejected charge with HTTP {resp.status}",
                      order_id=order["order_id"], body=resp.body.decode("utf-8", "replace")[:200])
            self.send_json(502, {"error": "payment rejected"})
            return 502
        result = resp.json()
        if result.get("status") != "approved":
            LOG.warning("payment not approved", order_id=order["order_id"],
                        result=str(result)[:200])
            self.send_json(402, {"error": "payment declined"})
            return 402
        with _history_lock:
            ORDER_HISTORY.setdefault(str(order["customer_id"]), deque(maxlen=50)).append(
                {"order_id": order["order_id"], "item": order["item"], "qty": order["qty"],
                 "amount": order["amount"], "payment_id": result.get("payment_id"),
                 "placed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        LOG.info("order completed", order_id=order["order_id"],
                 payment_id=result.get("payment_id"), attempts=resp.attempts)
        self.send_json(201, {"order_id": order["order_id"], "payment_id": result.get("payment_id")})
        return 201


def order_history(customer_id: str) -> dict:
    with _history_lock:
        orders = list(ORDER_HISTORY.get(customer_id, ()))
    return {"customer_id": customer_id, "orders": list(reversed(orders))}


def main():
    global LOG, TRACER, METRICS, PAYMENT
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "checkout-svc.yaml"))
    args = ap.parse_args()
    cfg = load_config(args.config)
    LOG = Logger(NAME, cfg.get("log_level", "INFO"))
    METRICS = Metrics(NAME)
    build = read_build_info(ROOT)
    TRACER = Tracer(NAME, {"service.version": build.get("version", "dev")})
    pay = cfg.get("payment", {})
    PAYMENT = ServiceClient(pay["base_url"], TRACER, METRICS, peer="payment-svc",
                            timeout_ms=pay.get("timeout_ms"), max_retries=pay.get("max_retries"),
                            retry_on=pay.get("retry_on"), backoff_ms=pay.get("backoff_ms"))
    METRICS.rate("requests")
    METRICS.ratio("error_rate", "errors", "requests")
    METRICS.percentile("latency_p50_ms", "latency_ms", 50)
    METRICS.percentile("latency_p95_ms", "latency_ms", 95)
    METRICS.rate("upstream_attempts")
    METRICS.rate("upstream_errors")
    METRICS.gauge("inflight_requests", lambda: _inflight)
    METRICS.rate("cart_requests")
    METRICS.ratio("cart_error_rate", "cart_errors", "cart_requests")
    METRICS.percentile("cart_latency_p95_ms", "cart_latency_ms", 95)
    METRICS.rate("client_errors")
    METRICS.gauge("active_carts", CARTS.size)
    LOG.count_errors(METRICS)
    svc = Service(NAME, int(cfg.get("port", 18101)), Handler, LOG, METRICS, ROOT)
    svc.serve(payment_client=PAYMENT.describe())


if __name__ == "__main__":
    main()
