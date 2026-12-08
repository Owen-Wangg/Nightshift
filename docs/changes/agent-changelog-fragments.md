### Added (changelog fragments)
- Each change adds one file `docs/changes/<slug>.md` instead of editing `docs/changelog.md`, so branches no longer conflict on the changelog. The format is in [docs/changes/README.md](README.md).
- `tools/build_changelog.py` (standard library only) assembles the fragments into a new dated section at the top of `docs/changelog.md` and deletes the fragments it used.
- Tests: `kr/tests/test_build_changelog.py`.
