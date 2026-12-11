### Changed (faster shell start)
- A command on a session used within the idle window (`State.session_is_fresh`) opens its shell directly with a 10 second open timeout, without the `invoke_agent_runtime` wake call first. If that open times out, conflicts or fails to connect before anything was sent, kr wakes the session and retries as before.
- The second and later shells of one `kr` process send the ready probe and the first script piece in one frame. The first shell still sends the probe alone. No runtime change is needed, so older runtime images work unchanged.
