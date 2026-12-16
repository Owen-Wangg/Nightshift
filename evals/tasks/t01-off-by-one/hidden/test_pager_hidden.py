import unittest

from pager import paginate


class PagerHidden(unittest.TestCase):
    def test_last_partial_page_keeps_every_item(self):
        self.assertEqual(paginate(list(range(10)), 4, 3), [9])

    def test_last_full_page(self):
        self.assertEqual(paginate(list(range(6)), 2, 3), [3, 4, 5])

    def test_single_item(self):
        self.assertEqual(paginate(["a"], 1, 5), ["a"])

    def test_empty_list(self):
        self.assertEqual(paginate([], 1, 5), [])

    def test_page_past_the_end(self):
        self.assertEqual(paginate(list(range(10)), 5, 3), [])

    def test_tuple_input(self):
        self.assertEqual(paginate((1, 2, 3), 1, 10), [1, 2, 3])

    def test_bad_per_page(self):
        with self.assertRaises(ValueError):
            paginate([1], 1, 0)


if __name__ == "__main__":
    unittest.main()
