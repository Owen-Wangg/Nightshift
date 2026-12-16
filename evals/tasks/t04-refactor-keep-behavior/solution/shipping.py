"""Shipping prices in cents."""

_RATES = {
    "CA": (700, 1200, 150),
    "US": (900, 1600, 220),
}
_WORLD = (2000, 3500, 400)
_EXPRESS_PERCENT = {"CA": 50, "US": 80}
_WORLD_EXPRESS_PERCENT = 150


def base_rate(country, weight_kg):
    if weight_kg <= 0:
        raise ValueError("weight_kg must be above 0")
    light, medium, per_kg = _RATES.get(country, _WORLD)
    if weight_kg <= 1:
        return light
    if weight_kg <= 5:
        return medium
    return medium + int((weight_kg - 5) * per_kg)


def apply_express(cost, country):
    return cost + cost * _EXPRESS_PERCENT.get(country, _WORLD_EXPRESS_PERCENT) // 100


def shipping_cost(country, weight_kg, express=False):
    cost = base_rate(country, weight_kg)
    return apply_express(cost, country) if express else cost
