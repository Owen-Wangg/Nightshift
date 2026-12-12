### Fixed (kr-remote)
- `sweep_job_processes`, `kill_process_group` and the spawn cleanup refuse a pid, group or session below 2 and the caller's own pid, group and session, so a job's cleanup can no longer send SIGHUP to sibling jobs on the same VM (exit 129, "terminated by signal 1").
