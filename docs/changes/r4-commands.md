### Faster resume, status and fan waits; exec keeps its exit code

- `kr resume` no longer wakes a session kr already knows has ended (stopped, past the 8 hour cap, or idle 10 minutes past the idle timeout with every job on it finished). That saves about 25 s and an empty microVM per resume; the fallback now asks for a `resume` session for the job's repository. Any doubt (a job without an exit code, an S3 error, a recently used session) keeps the probe.
- `kr status` reads S3 first even when a session is fresh and asks the session only when S3 fails or a newly recorded job has no S3 copy yet (older images).
- `kr fan --stop-when-done` polls S3 every 1 to 3 s (was 3 to 15 s).
- Fixed: a start the runtime refused followed by a dropped connection is now an error, not a job to follow. Ctrl+C after the job already finished makes `kr exec` return the job's real exit code, not 130.
