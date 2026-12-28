"""Offline order lifecycle simulator. No broker transport or credentials."""
from __future__ import annotations
from dataclasses import dataclass, field
from copy import deepcopy
import json
import os
import tempfile
from pathlib import Path


LOTS = {"1321": 10, "1306": 10, "1475": 10, "2558": 1, "1540": 1}


@dataclass
class PaperGateway:
    cash: int = 500000
    holdings: dict = field(default_factory=dict)
    orders: dict = field(default_factory=dict)
    stopped: bool = False
    initial_cash: int | None = None

    def __post_init__(self):
        if self.initial_cash is None:
            self.initial_cash = self.cash

    def reconcile(self):
        cash = self.initial_cash
        holdings = {}
        reserved_cash = 0
        reserved_holdings = {}
        fill_ids = set()
        for order in self.orders.values():
            if fill_ids.intersection(order["fills"]):
                return False
            fill_ids.update(order["fills"])
            symbol, side, quantity, limit = order["request"]
            if symbol not in LOTS or side not in {"BUY", "SELL"} or quantity <= 0:
                return False
            sign = 1 if side == "BUY" else -1
            if order["status"] == "OPEN":
                if self.stopped:
                    return False
                if side == "BUY":
                    reserved_cash += order["remaining"] * limit
                else:
                    reserved_holdings[symbol] = reserved_holdings.get(symbol, 0) + order["remaining"]
            filled = sum(q for q, _ in order["fills"].values())
            if (filled + order["remaining"] != quantity or order["remaining"] < 0
                    or any(q <= 0 or price <= 0 for q,price in order["fills"].values())
                    or order["status"] not in {"OPEN", "FILLED", "CANCELLED"}
                    or (order["status"] == "FILLED") != (order["remaining"] == 0)):
                return False
            for q, price in order["fills"].values():
                if (side == "BUY" and price > limit) or (side == "SELL" and price < limit):
                    return False
                cash -= sign * q * price
                holdings[symbol] = holdings.get(symbol, 0) + sign * q
        return (cash == self.cash and cash >= reserved_cash
                and all(q >= 0 for q in holdings.values())
                and all(q <= holdings.get(c,0) for c,q in reserved_holdings.items())
                and {k:v for k,v in holdings.items() if v} ==
                    {k:v for k,v in self.holdings.items() if v})

    def submit(self, order_id, symbol, side, quantity, limit_yen):
        if not isinstance(order_id, str) or not order_id.strip():
            raise ValueError("Missing paper order identifier")
        if order_id in self.orders:
            old = self.orders[order_id]
            if old["request"] != (symbol, side, quantity, limit_yen):
                raise ValueError("Conflicting order ID")
            return deepcopy(old)
        if self.stopped:
            raise ValueError("Paper gateway stopped")
        if (symbol not in LOTS or side not in {"BUY", "SELL"}
                or type(quantity) is not int or quantity <= 0 or quantity % LOTS[symbol]
                or type(limit_yen) is not int or limit_yen <= 0):
            raise ValueError("Invalid paper order")
        reserved_cash = sum(o["remaining"] * o["request"][3] for o in self.orders.values()
                            if o["status"] == "OPEN" and o["request"][1] == "BUY")
        reserved_qty = sum(o["remaining"] for o in self.orders.values()
                           if o["status"] == "OPEN" and o["request"][:2] == (symbol, "SELL"))
        if side == "BUY" and quantity * limit_yen > self.cash - reserved_cash:
            raise ValueError("Insufficient available cash")
        if side == "SELL" and quantity > self.holdings.get(symbol, 0) - reserved_qty:
            raise ValueError("Insufficient available holdings")
        self.orders[order_id] = {"request": (symbol, side, quantity, limit_yen),
                                 "remaining": quantity, "status": "OPEN", "fills": {}}
        return deepcopy(self.orders[order_id])

    def fill(self, order_id, fill_id, quantity, price_yen):
        if not isinstance(fill_id, str) or not fill_id.strip():
            raise ValueError("Missing paper fill identifier")
        order = self.orders[order_id]
        if any(fill_id in other["fills"] for key, other in self.orders.items() if key != order_id):
            raise ValueError("Duplicate fill identifier across orders")
        if fill_id in order["fills"]:
            if order["fills"][fill_id] != (quantity, price_yen):
                raise ValueError("Conflicting fill ID")
            return
        symbol, side, _, limit = order["request"]
        if (self.stopped or order["status"] != "OPEN" or type(quantity) is not int
                or not 0 < quantity <= order["remaining"] or type(price_yen) is not int
                or price_yen <= 0 or (side == "BUY" and price_yen > limit)
                or (side == "SELL" and price_yen < limit)):
            raise ValueError("Invalid simulated fill")
        sign = 1 if side == "BUY" else -1
        self.cash -= sign * quantity * price_yen
        self.holdings[symbol] = self.holdings.get(symbol, 0) + sign * quantity
        order["remaining"] -= quantity
        order["fills"][fill_id] = (quantity, price_yen)
        if order["remaining"] == 0:
            order["status"] = "FILLED"

    def cancel(self, order_id):
        order = self.orders[order_id]
        if order["status"] == "OPEN":
            order["status"] = "CANCELLED"
        return self.response(order_id)

    def response(self, order_id):
        order = self.orders[order_id]
        return {"order_id": order_id, "status": order["status"],
                "requested_quantity": order["request"][2],
                "filled_quantity": sum(q for q, _ in order["fills"].values()),
                "remaining_quantity": order["remaining"],
                "real_money": False}

    def stop(self):
        self.stopped = True
        for order_id in self.orders:
            self.cancel(order_id)

    def save(self, path):
        """Atomically save an offline simulation checkpoint."""
        if not self.reconcile():
            raise ValueError("Cannot save inconsistent paper ledger")
        path = Path(path)
        payload = {"cash": self.cash, "holdings": self.holdings,
                   "orders": self.orders, "stopped": self.stopped,
                   "initial_cash": self.initial_cash,
                   "real_money": False}
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".paper-order-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    @classmethod
    def load(cls, path):
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if payload.get("real_money") is not False:
            raise ValueError("Invalid paper checkpoint")
        gateway = cls(cash=payload["cash"], holdings=payload["holdings"],
                      orders=payload["orders"], stopped=payload["stopped"],
                      initial_cash=payload.get("initial_cash"))
        for order in gateway.orders.values():
            order["request"] = tuple(order["request"])
            order["fills"] = {k: tuple(v) for k, v in order["fills"].items()}
            if order["remaining"] != order["request"][2] - sum(v[0] for v in order["fills"].values()):
                raise ValueError("Order quantity mismatch")
        if gateway.cash < 0 or any(q < 0 for q in gateway.holdings.values()):
            raise ValueError("Invalid paper balance")
        if payload.get("initial_cash") is not None and not gateway.reconcile():
            raise ValueError("Paper ledger reconciliation failed")
        return gateway
