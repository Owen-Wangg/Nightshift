### Warm merge venv is rebuilt when it was tampered with

- The warm venv a merge reuses is keyed by the `uv.lock` hash, the python version, the uv version and the platform. Beside it ns stores a hash of the `site-packages` entry list. A venv whose list changed since the last run, or that has no recorded hash, is rebuilt before the next test run (about 0.1 s of the 5.4 s the warm venv saves).
- After a test run, a `.pth`, `sitecustomize.py` or `usercustomize.py` that no installed package owns (it is in no `dist-info/RECORD`) makes ns delete the venv at once, so a branch's tests cannot leave code that runs in later merges.
