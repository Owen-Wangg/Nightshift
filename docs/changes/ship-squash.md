### Changed (ns ship)
- `ns ship` squash-merges the PR (`gh pr merge --squash --match-head-commit`), so `main` gets one commit per ship and no merge commit. The subject is the PR title; the body is the PR number and one bullet per unique commit subject (at most 25).
- `Tests: passed` is printed only when the tested head's tree equals the tree of the squash commit on `main`.
- Merged branches are deleted when they are ancestors of the tested integration head that was squash-merged. All other safety rules are unchanged.
