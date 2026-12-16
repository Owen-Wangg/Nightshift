import unittest

import orders


def bad(code):
    return {"status": 400, "error": code}


class OrdersHidden(unittest.TestCase):
    def setUp(self):
        orders.reset()

    def test_valid_order_is_stripped_and_stored(self):
        result = orders.create_order({"sku": "  A1 ", "qty": 3, "note": "ignored"})
        self.assertEqual(result, {"status": 201, "order": {"sku": "A1", "qty": 3}})
        self.assertEqual(orders.stored_orders(), [{"sku": "A1", "qty": 3}])

    def test_boundaries(self):
        self.assertEqual(orders.create_order({"sku": "A", "qty": 1})["status"], 201)
        self.assertEqual(orders.create_order({"sku": "A", "qty": 100})["status"], 201)
        self.assertEqual(orders.create_order({"sku": "A", "qty": 0}), bad("invalid_qty"))
        self.assertEqual(orders.create_order({"sku": "A", "qty": 101}), bad("invalid_qty"))

    def test_payload_not_a_dict(self):
        for payload in (None, [], "x", 5):
            with self.subTest(payload=payload):
                self.assertEqual(orders.create_order(payload), bad("invalid_payload"))

    def test_missing_fields(self):
        self.assertEqual(orders.create_order({"qty": 1}), bad("missing_field:sku"))
        self.assertEqual(orders.create_order({"sku": "A"}), bad("missing_field:qty"))
        self.assertEqual(orders.create_order({}), bad("missing_field:sku"))

    def test_invalid_sku(self):
        for sku in ("", "   ", 5, None, ["A"]):
            with self.subTest(sku=sku):
                self.assertEqual(orders.create_order({"sku": sku, "qty": 1}), bad("invalid_sku"))

    def test_invalid_qty(self):
        for qty in (-1, 2.0, "3", None, True, False):
            with self.subTest(qty=qty):
                self.assertEqual(orders.create_order({"sku": "A", "qty": qty}), bad("invalid_qty"))

    def test_check_order_sku_before_qty(self):
        self.assertEqual(orders.create_order({"sku": "", "qty": 0}), bad("invalid_sku"))

    def test_failures_store_nothing(self):
        orders.create_order({"sku": "A", "qty": 0})
        orders.create_order({"qty": 1})
        self.assertEqual(orders.stored_orders(), [])


if __name__ == "__main__":
    unittest.main()
