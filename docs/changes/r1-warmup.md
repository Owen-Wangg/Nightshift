### Warm-up runs its steps in parallel

`kiro/warmup.py` now runs the independent warm-up steps in a pool of 8 threads under the same deadline, biggest cold reads first (claude, kiro-cli). The git repository steps stay in order inside one task, each with its own temp folder, and the tmux session name is unique. New pre-reads: jq, aws, the guard hook (run once with a harmless hook JSON) and playwright when present. A failing step is logged and never fails the warm-up.
