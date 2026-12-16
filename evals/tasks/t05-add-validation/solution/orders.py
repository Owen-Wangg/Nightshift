"""A tiny order endpoint."""

_ORDERS = []


def _bad(code):
    return {"status": 400, "error": code}


def create_order(payload):
    if not isinstance(payload, dict):
        return _bad("invalid_payload")
    for field in ("sku", "qty"):
        if field not in payload:
            return _bad(f"missing_field:{field}")
    sku, qty = payload["sku"], payload["qty"]
    if not isinstance(sku, str) or not sku.strip():
        return _bad("invalid_sku")
    if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= 100:
        return _bad("invalid_qty")
    order = {"sku": sku.strip(), "qty": qty}
    _ORDERS.append(order)
    return {"status": 201, "order": order}


def stored_orders():
    return list(_ORDERS)


def reset():
    _ORDERS.clear()
