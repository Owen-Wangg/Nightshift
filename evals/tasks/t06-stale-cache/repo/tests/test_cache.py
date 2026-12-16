import unittest

from cache import TTLCache


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class CacheTest(unittest.TestCase):
    def test_set_and_get(self):
        cache = TTLCache(10, clock=Clock())
        cache.set("a", 1)
        self.assertEqual(cache.get("a"), 1)

    def test_expiry(self):
        clock = Clock()
        cache = TTLCache(10, clock=clock)
        cache.set("a", 1)
        clock.now = 10
        self.assertIsNone(cache.get("a"))


if __name__ == "__main__":
    unittest.main()
