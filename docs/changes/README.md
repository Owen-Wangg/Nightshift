# Changelog fragments

Each change adds one file `docs/changes/<slug>.md`. Nobody edits `docs/changelog.md` by hand, so two branches never conflict on it. Use the branch name or a short description as the slug, for example `docs/changes/agent-changelog-fragments.md`.

## Format

A fragment starts with one `### ` heading that names the feature, followed by a bullet list:

```markdown
### Added (kr example)
- `kr example` does something. One bullet per user-visible change.
```

Rules checked by the script: the first line is a `### ` heading, there is content after it, and there is no `#` or `##` heading in the file. Markdown, flags and links follow the same rules as the rest of the docs.

## Building the changelog

At release time (or whenever the maintainer wants to fold the fragments in), run from the repository root:

```bash
python tools/build_changelog.py [--date YYYY-MM-DD]
```

The script (standard library only) reads every `docs/changes/*.md` except `README.md`, in file name order, and inserts one section `## <date>` (default: today) above the first `## ` heading of `docs/changelog.md`. It then deletes the fragments it used. With no fragments it changes nothing. If a fragment is malformed, it prints the file name and exits with 1 without touching anything.
