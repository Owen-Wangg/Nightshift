"""A tiny order endpoint."""

_ORDERS = []


def create_order(payload):
    order = {"sku": payload["sku"], "qty": payload["qty"]}
    _ORDERS.append(order)
    return {"status": 201, "order": order}


def stored_orders():
    return list(_ORDERS)


def reset():
    _ORDERS.clear()
