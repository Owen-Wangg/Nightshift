### Faster guard hook

- The guard is precompiled to `guard.pyc` at image build and the hook runs it from there. A missing, stale (older than `guard.py`) or unloadable pyc falls back to the source, so the check is never skipped. 100 hook calls dropped from about 6.1 s to about 4.1 s. `guard.py` and its messages are unchanged.
