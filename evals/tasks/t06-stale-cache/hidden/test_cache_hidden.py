import unittest

from cache import TTLCache


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class CacheHidden(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.cache = TTLCache(5, clock=self.clock)

    def test_invalidate_then_get_returns_default(self):
        self.cache.set("a", 1)
        self.cache.invalidate("a")
        self.assertIsNone(self.cache.get("a"))
        self.assertEqual(self.cache.get("a", "gone"), "gone")

    def test_invalidate_unknown_key_is_fine(self):
        self.cache.invalidate("nope")
        self.assertEqual(len(self.cache), 0)

    def test_set_after_invalidate_works_and_expires_again(self):
        self.cache.set("a", 1)
        self.cache.invalidate("a")
        self.cache.set("a", 2)
        self.assertEqual(self.cache.get("a"), 2)
        self.clock.now += 5
        self.assertIsNone(self.cache.get("a"))

    def test_expiry_boundary(self):
        self.cache.set("a", 1)
        self.clock.now += 4.9
        self.assertEqual(self.cache.get("a"), 1)
        self.clock.now += 0.1
        self.assertIsNone(self.cache.get("a"))

    def test_len_counts_only_valid_entries(self):
        self.cache.set("a", 1)
        self.cache.set("b", 2)
        self.cache.invalidate("a")
        self.assertEqual(len(self.cache), 1)
        self.clock.now += 5
        self.assertEqual(len(self.cache), 0)

    def test_other_keys_are_untouched(self):
        self.cache.set("a", 1)
        self.cache.set("b", 2)
        self.cache.invalidate("a")
        self.assertEqual(self.cache.get("b"), 2)

    def test_falsy_values_are_returned(self):
        self.cache.set("zero", 0)
        self.assertEqual(self.cache.get("zero", "default"), 0)


if __name__ == "__main__":
    unittest.main()
