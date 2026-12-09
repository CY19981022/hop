"""Stock levels and reservations."""

import time

HOLD_SECONDS = 15 * 60


class InsufficientStock(Exception):
    pass


class Stock:
    def __init__(self, levels, clock=time.time):
        self.levels = dict(levels)
        self.clock = clock
        self._holds = {}  # id -> (sku, qty, expires_at)
        self._next_id = 1

    def on_hand(self, sku):
        return self.levels.get(sku, 0)

    def _active(self):
        now = self.clock()
        self._holds = {k: v for k, v in self._holds.items() if v[2] > now}
        return self._holds

    def available(self, sku):
        held = sum(q for s, q, _ in self._active().values() if s == sku)
        return self.on_hand(sku) - held

    def reserve(self, sku, qty):
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            raise ValueError("qty must be a positive int")
        if qty > self.available(sku):
            raise InsufficientStock(sku)
        rid = self._next_id
        self._next_id += 1
        self._holds[rid] = (sku, qty, self.clock() + HOLD_SECONDS)
        return rid

    def release(self, rid):
        self._holds.pop(rid, None)
