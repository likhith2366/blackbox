"""Server-side shopping carts and the product catalog for checkout-svc.

Carts live in memory (one per customer) and are lost on restart, like a session cache.
"""
from __future__ import annotations

import threading

# sku -> (display name, unit price in USD)
CATALOG = {
    "sku-1001": ("Canvas tote bag", 18.50),
    "sku-1002": ("Ceramic mug", 12.00),
    "sku-2040": ("Desk lamp", 46.90),
    "sku-3310": ("Wool throw", 79.00),
    "sku-4420": ("Wireless headphones", 149.00),
    "sku-5005": ("Espresso grinder", 229.00),
    "sku-7781": ("Standing desk frame", 349.00),
}
MAX_QTY = 9


class CartError(ValueError):
    """A request the cart cannot accept (unknown product, bad quantity)."""


class CartStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._carts: dict[str, dict[str, dict]] = {}

    def view(self, customer_id: str) -> dict:
        with self._lock:
            lines = [dict(line) for line in self._carts.get(customer_id, {}).values()]
        items = [{"sku": ln["sku"], "name": ln["name"], "price": ln["price"], "qty": ln["qty"],
                  "line_total": round(ln["price"] * ln["qty"], 2)} for ln in lines]
        return {"customer_id": customer_id, "items": items,
                "total": round(sum(i["line_total"] for i in items), 2)}

    def set_qty(self, customer_id: str, sku: str, qty: int) -> dict:
        if sku not in CATALOG:
            raise CartError(f"unknown product {sku}")
        if not 0 <= qty <= MAX_QTY:
            raise CartError(f"quantity must be between 0 and {MAX_QTY}")
        with self._lock:
            cart = self._carts.setdefault(customer_id, {})
            if qty == 0:
                cart.pop(sku, None)
            elif sku in cart:
                cart[sku]["qty"] = qty
            else:
                name, price = CATALOG[sku]
                cart[sku] = {"sku": sku, "name": name, "price": price, "qty": qty}
        return self.view(customer_id)

    def remove(self, customer_id: str, sku: str) -> dict:
        with self._lock:
            self._carts.get(customer_id, {}).pop(sku, None)
        return self.view(customer_id)

    def size(self) -> int:
        with self._lock:
            return len(self._carts)


def products() -> list[dict]:
    return [{"sku": sku, "name": name, "price": price} for sku, (name, price) in CATALOG.items()]
