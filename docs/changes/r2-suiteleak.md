### Test suite: no busy reader thread

- The console test double blocks on an event instead of spinning when `time.sleep` is patched, so it no longer leaks a busy thread that slows later tests.
- A new autouse check in `conftest.py` fails any test that leaves a non-daemon thread running.
