# cache

`TTLCache(ttl, clock=time.monotonic)` keeps values for `ttl` seconds.

- `set(key, value)` stores a value; it expires `ttl` seconds after the call, as read from `clock()`.
- `get(key, default=None)` returns the value, or `default` when the key is unknown, expired or invalidated.
- `invalidate(key)` forgets a key now. Invalidating an unknown key does nothing.
- `len(cache)` counts the entries that are still valid.

A value expires when `clock() >= stored_at + ttl`.
