### Fixed (test suite)
- One autouse fixture resets pool holds, the `ns exec` older-image sets, the git probe cache and the doctor failure count before and after every test, so an order-dependent failure in `test_speed_session.py` (leftover `pool._HELD` entries and heartbeat threads) no longer happens.
- SIGALRM is restored after each test like SIGTERM, SIGINT and SIGHUP.
- The token vault tests patch `boto3.client` instead of replacing `sys.modules["boto3"]`, which made a later `bedrock_agentcore` import fail under load.
