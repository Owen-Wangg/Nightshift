### kr office: exec exit codes are the command's own

- A failed `kr exec` job showed the kr meaning of its exit code, so a command that exited 3 read "no API key
  for the engine". Exec jobs now show "the command exited with N"; only the time limit, cancel and signal codes
  (124, 130, 137, 143) keep their kr meaning. The no-branch note is no longer added to an exec job's reason.
