### Speed
- `ns exec`, `run`, `fan` and `merge` take an idle warm pool session when none is current, as `--new-session` did, and start cold only when the pool has none.
- `ns pool start` drops pool entries for ended sessions and keeps the pool at 16 sessions in total.
