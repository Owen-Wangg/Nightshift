"""A small time-to-live cache."""

import time


class TTLCache:
    def __init__(self, ttl, clock=time.monotonic):
        self.ttl = ttl
        self.clock = clock
        self._values = {}
        self._expires = {}

    def set(self, key, value):
        self._values[key] = value
        self._expires[key] = self.clock() + self.ttl

    def get(self, key, default=None):
        if key not in self._values:
            return default
        if self.clock() >= self._expires.get(key, float("inf")):
            self._drop(key)
            return default
        return self._values[key]

    def invalidate(self, key):
        self._expires.pop(key, None)

    def _drop(self, key):
        self._values.pop(key, None)
        self._expires.pop(key, None)

    def __len__(self):
        now = self.clock()
        return sum(1 for key in self._values if now < self._expires.get(key, float("inf")))
