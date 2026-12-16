import unittest

import orders


class OrdersTest(unittest.TestCase):
    def setUp(self):
        orders.reset()

    def test_valid_order(self):
        result = orders.create_order({"sku": "A1", "qty": 2})
        self.assertEqual(result, {"status": 201, "order": {"sku": "A1", "qty": 2}})
        self.assertEqual(orders.stored_orders(), [{"sku": "A1", "qty": 2}])


if __name__ == "__main__":
    unittest.main()
