### Tests

- Test helpers write files without `write_text(newline=)`, so they run on Python 3.9.
- `pytest-timeout` (120 s, thread method) fails a hung test by name.
- The isolation tests run the reset fixture directly instead of relying on test order.
