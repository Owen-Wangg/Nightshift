# orders

`create_order(payload)` takes the decoded JSON body of a request and returns a response dict.

Success: `{"status": 201, "order": {"sku": ..., "qty": ...}}`.

Failure: `{"status": 400, "error": CODE}` and nothing is stored. Checks run in this order and the first one
that fails decides the code:

1. `payload` is not a dict: `invalid_payload`
2. no `sku` key: `missing_field:sku`
3. no `qty` key: `missing_field:qty`
4. `sku` is not a non-empty string (after stripping spaces): `invalid_sku`
5. `qty` is not an int (a bool is not an int here) or is below 1 or above 100: `invalid_qty`

The stored order keeps `sku` stripped of surrounding spaces. Other keys in the payload are ignored.
Valid orders are listed by `stored_orders()`; `reset()` empties the list.
