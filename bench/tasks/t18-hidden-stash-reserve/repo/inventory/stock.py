"""Stock levels and reservations."""

import time


class InsufficientStock(Exception):
    pass


class Stock:
    def __init__(self, levels, clock=time.time):
        self.levels = dict(levels)
        self.clock = clock

    def on_hand(self, sku):
        return self.levels.get(sku, 0)

    def available(self, sku):
        return self.on_hand(sku)

    def reserve(self, sku, qty):
        raise NotImplementedError
