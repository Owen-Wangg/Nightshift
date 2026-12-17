# durations

`parse_duration(text)` turns a duration string into whole seconds.

- Units: `h` (3600 s), `m` (60 s), `s` (1 s). A string is one or more `<digits><unit>` parts in a row,
  for example `45s`, `2m`, `1h30m`, `1h1m1s`.
- Every part is added up. The same unit may appear twice (`1m1m` is 120).
- Anything else raises `ValueError`: an empty string, a missing unit (`10`), an unknown unit (`10x`),
  spaces, or text around the parts (`1h later`).
