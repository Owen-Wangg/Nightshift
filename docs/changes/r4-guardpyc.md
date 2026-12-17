### Guard hook tests run from a compiled copy

The guard hook tests (`test_guard_hook`, `test_guard_launcher`, `test_guard_improvements`) now run a temp copy of
`kiro/guard/hooks` with a fresh `guard.pyc`, as the VM image does, instead of compiling `guard.py` on every call.
Helper: `ns/tests/guard_pyc.py` (one copy per xdist worker, undone per test). The stale and missing pyc fallback
cases stay in `test_guard_pyc.py`. The guard tests that build a repo also set `GIT_CONFIG_NOSYSTEM`. The four-file
guard set drops from 21.6 s to 12.2 s wall under `-n 8`. The audits (qa3, qa4, qa5) list no open bug in these files.
