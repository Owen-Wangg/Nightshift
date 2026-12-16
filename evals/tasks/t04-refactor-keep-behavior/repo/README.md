# shipping

`shipping_cost(country, weight_kg, express=False)` returns the shipping price in whole cents.

- Countries: `CA`, `US`, anything else is "world".
- Weight bands decide the rate. A weight of 0 or less raises `ValueError`.
- `express=True` adds a surcharge: 50% for `CA`, 80% for `US`, 150% for the rest (rounded down to whole cents).

The function repeats the same lookup in every country branch. Task: split it into two helpers,
`base_rate(country, weight_kg)` (the price before express) and `apply_express(cost, country)` (the express
surcharge), and keep every result identical.
