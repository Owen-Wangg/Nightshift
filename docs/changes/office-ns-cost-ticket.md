### Office: ns names, cost, safer link

- The office page and server say `ns` and "Nightshift office"; the help desk accepts `ns`, `night` and `kr` fixes.
- A wrong or old link shows a small page ("run `ns office` again") and a stale tab stops polling on 403.
- Job cost shows in the panel, and the header shows today's total.
- An empty office shows a 3-step card.
- `ns office` prints a one-time ticket URL by default (`KR_OFFICE_SHOW_TOKEN=1` for the old token URL) and says not to share it.
- `KR_OFFICE_DEBUG=1` logs method, path, status and exception class of each request to stderr.
- On Linux the browser opens only when a display is set; GitHub links are clickable only when the repo is known.
