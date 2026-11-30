"""Seeded load generator for checkout-svc.

    python -m demo.loadgen --duration 30 --rps 5 --seed 7

The order stream (arrival gaps, customers, amounts, notes) is a pure function of the
seed; only the services' responses vary between runs.

Alongside each order a simulated shopper uses the cart API the way the web shop does (add,
change quantity, remove, view) and, like the web shop, reports problems it runs into to
POST /client-errors. The cart activity uses its own random stream, so the order stream is
unchanged. --no-cart turns it off.
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from demo.paths import PORTS
from demo.timeutil import iso

ITEMS = ["sku-1001", "sku-1002", "sku-2040", "sku-3310", "sku-4420", "sku-5005", "sku-7781"]
NOTES = ["leave at front desk", "gift wrap please", "ring the bell twice", "deliver after 6pm",
         "no plastic bags", "call on arrival", "please include receipt"]


def _call(method: str, path: str, body: dict | None = None) -> tuple[int, dict | None]:
    url = f"http://127.0.0.1:{PORTS['checkout-svc']}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return -1, None


def cart_problem(cart: dict | None) -> str | None:
    """The same checks the web shop makes before it shows a cart (demo/web ShopPage)."""
    if not isinstance(cart, dict) or not isinstance(cart.get("items"), list):
        return "cart could not be shown: response has no items list"
    return None


def shop_session(rnd: random.Random, customer_id: int) -> list[str]:
    """One shopper's cart actions; returns the problems reported to POST /client-errors."""
    problems: list[tuple[str, str]] = []
    base = f"/cart/{customer_id}"

    def act(action: str, method: str, path: str, body: dict | None = None) -> dict | None:
        status, cart = _call(method, base + path, body)
        if not 200 <= status < 300:
            problems.append((action, f"{action} failed (HTTP {status})" if status > 0 else f"{action} failed: no response"))
            return None
        why = cart_problem(cart)
        if why:
            problems.append((action, why))
            return None
        return cart

    def qty_of(cart, sku):
        return next((i.get("qty") for i in cart["items"] if i.get("sku") == sku), None)

    if rnd.random() < 0.3:                                         # browse / search the catalog
        q = rnd.choice(["", "mug", "lamp", "desk", "bag", "wool"])
        action = "search products" if q else "load products"
        status, body = _call("GET", f"/products?q={q}" if q else "/products")
        if not 200 <= status < 300:
            problems.append((action, f"{action} failed (HTTP {status})"))
        elif not isinstance((body or {}).get("products"), list):
            problems.append((action, "products could not be shown: response has no products list"))
    if rnd.random() < 0.25:                                        # look at past orders
        status, body = _call("GET", f"/customers/{customer_id}/orders")
        if not 200 <= status < 300:
            problems.append(("load order history", f"load order history failed (HTTP {status})"))
        elif not isinstance((body or {}).get("orders"), list):
            problems.append(("load order history", "order history could not be shown: response has no orders list"))
    sku = rnd.choice(ITEMS)
    qty = rnd.randint(1, 3)
    cart = act("add to cart", "PUT", f"/items/{sku}", {"qty": qty})
    if cart is not None and rnd.random() < 0.6:
        new = min(9, qty + 1)
        cart = act("change quantity", "PUT", f"/items/{sku}", {"qty": new})
        if cart is not None and qty_of(cart, sku) != new:
            problems.append(("change quantity", "change quantity did nothing: quantity not updated"))
    if rnd.random() < 0.4:
        other = rnd.choice([i for i in ITEMS if i != sku])
        if act("add to cart", "PUT", f"/items/{other}", {"qty": 1}) is not None:
            cart = act("remove from cart", "DELETE", f"/items/{other}")
            if cart is not None and qty_of(cart, other) is not None:
                problems.append(("remove from cart", "remove from cart did nothing: item still in cart"))
    act("refresh cart", "GET", "")
    act("remove from cart", "DELETE", f"/items/{sku}")          # bought (or abandoned): empty the cart
    for action, message in problems:
        _call("POST", "/client-errors", {"message": message, "page": "shop", "action": action,
                                         "customer_id": customer_id, "detail": "reported by the shop client"})
    return [m for _, m in problems]


def make_order(rnd: random.Random, n: int, seed: int) -> dict:
    r = rnd.random()
    if r < 0.04:
        amount = round(rnd.uniform(1.0, 4.99), 2)
    elif r < 0.14:
        amount = round(rnd.uniform(301.0, 900.0), 2)
    else:
        amount = round(rnd.uniform(10.0, 299.0), 2)
    order = {"order_id": f"ord-{seed:02d}{n:05d}", "customer_id": rnd.randint(1, 20000),
             "item": rnd.choice(ITEMS), "qty": rnd.randint(1, 3), "amount": amount, "currency": "USD"}
    if rnd.random() < 0.12:
        order["note"] = rnd.choice(NOTES)
    return order


class LoadGenerator:
    """schedule: list of (start_offset_s, rps); special: {order_index: extra fields}."""

    def __init__(self, schedule, seed: int, out_path: Path | None = None,
                 special: dict[int, dict] | None = None, workers: int = 64, cart: bool = True):
        self.schedule = sorted(schedule)
        self.seed = seed
        self.special = special or {}
        self.out_path = out_path
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.stats = {"sent": 0, "ok": 0, "failed": 0, "cart_sessions": 0, "cart_problems": 0}
        self.cart = cart
        self.thread = None

    def _rps_at(self, t: float) -> float:
        rps = 0.0
        for start, r in self.schedule:
            if t >= start:
                rps = r
        return rps

    def _send(self, order: dict):
        url = f"http://127.0.0.1:{PORTS['checkout-svc']}/orders"
        t0 = time.time()
        status = 0
        try:
            req = urllib.request.Request(url, data=json.dumps(order).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except Exception:
            status = -1
        rec = {"ts": iso(t0), "order_id": order["order_id"], "status": status,
               "latency_ms": round((time.time() - t0) * 1000, 1)}
        with self._lock:
            self.stats["ok" if 200 <= status < 300 else "failed"] += 1
            if self.out_path:
                with open(self.out_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")

    def _shop(self, rnd: random.Random, customer_id: int):
        problems = shop_session(rnd, customer_id)
        with self._lock:
            self.stats["cart_sessions"] += 1
            self.stats["cart_problems"] += len(problems)

    def _run(self, duration: float):
        rnd = random.Random(self.seed)
        cart_rnd = random.Random(self.seed + 1000)          # separate stream: the orders stay the same
        start = time.time()
        next_t = 0.0
        n = 0
        while not self._stop.is_set():
            rps = self._rps_at(next_t)
            gap = rnd.expovariate(rps) if rps > 0 else 0.5
            next_t += gap
            if next_t >= duration:
                break
            order = make_order(rnd, n, self.seed)
            order.update(self.special.get(n, {}))
            n += 1
            delay = start + next_t - time.time()
            if delay > 0 and self._stop.wait(delay):
                break
            if rps <= 0:
                continue
            with self._lock:
                self.stats["sent"] += 1
            self.pool.submit(self._send, order)
            if self.cart:
                self.pool.submit(self._shop, random.Random(cart_rnd.random()), order["customer_id"])

    def start(self, duration: float):
        self.thread = threading.Thread(target=self._run, args=(duration,), daemon=True)
        self.thread.start()

    def stop(self, wait: bool = True):
        self._stop.set()
        if self.thread:
            self.thread.join()
        self.pool.shutdown(wait=wait)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=30)
    ap.add_argument("--rps", type=float, default=5)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-cart", action="store_true", help="orders only, no simulated cart activity")
    args = ap.parse_args()
    lg = LoadGenerator([(0, args.rps)], args.seed, cart=not args.no_cart)
    lg.start(args.duration)
    lg.thread.join()
    lg.stop()
    print(json.dumps(lg.stats))


if __name__ == "__main__":
    main()
