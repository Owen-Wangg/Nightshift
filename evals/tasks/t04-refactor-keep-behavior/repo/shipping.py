"""Shipping prices in cents."""


def shipping_cost(country, weight_kg, express=False):
    if weight_kg <= 0:
        raise ValueError("weight_kg must be above 0")
    if country == "CA":
        if weight_kg <= 1:
            cost = 700
        elif weight_kg <= 5:
            cost = 1200
        else:
            cost = 1200 + int((weight_kg - 5) * 150)
        if express:
            cost = cost + cost * 50 // 100
    elif country == "US":
        if weight_kg <= 1:
            cost = 900
        elif weight_kg <= 5:
            cost = 1600
        else:
            cost = 1600 + int((weight_kg - 5) * 220)
        if express:
            cost = cost + cost * 80 // 100
    else:
        if weight_kg <= 1:
            cost = 2000
        elif weight_kg <= 5:
            cost = 3500
        else:
            cost = 3500 + int((weight_kg - 5) * 400)
        if express:
            cost = cost + cost * 150 // 100
    return cost
