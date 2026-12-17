### Changed (ns flow)
- `ns flow` no longer waits for a whole batch. A task's test job starts as soon as its worker exits 0, a task's fix job starts as soon as its worker or test has failed, and the review starts when the last test has passed. The step order, the markers, the review and ownership checks, the fix-round and job limits, the session stop rules and the exit codes are unchanged.
- Jobs started early that the flow never needs (for example when another worker times out) are listed with the note `started early, not used` and counted in "Jobs started".
