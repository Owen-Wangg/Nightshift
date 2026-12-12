### Fixed and faster (kr flow)
- A single S3 hiccup no longer aborts a flow with five or more jobs running: a poll in which reads fail counts as one error, and a clean poll resets the count (5 failed polls in a row still stop the flow, as documented).
- `kr flow` polls for finished jobs at most every 2 seconds (4 seconds with more than 4 jobs running) instead of 6 and 15, so each handoff between jobs starts sooner.
- A test job that could not be started is started again as soon as its worker ends, without waiting for the slowest worker of the batch. The retry limit is unchanged.
