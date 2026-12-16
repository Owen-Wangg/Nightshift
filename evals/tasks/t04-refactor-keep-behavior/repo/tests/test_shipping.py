import unittest

from shipping import shipping_cost


class ShippingTest(unittest.TestCase):
    def test_canada_light(self):
        self.assertEqual(shipping_cost("CA", 1), 700)

    def test_us_express(self):
        self.assertEqual(shipping_cost("US", 2, express=True), 2880)

    def test_bad_weight(self):
        with self.assertRaises(ValueError):
            shipping_cost("CA", 0)


if __name__ == "__main__":
    unittest.main()
