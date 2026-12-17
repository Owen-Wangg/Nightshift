### `ns` fails fast and clearly when offline or logged out

When AWS can't be reached, `ns` now gives up after about 20 s (it used to retry for over two minutes) and connections time out after 5 s instead of 10 s. Each case prints one line without a traceback: offline or DNS failure, expired SSO login (`aws sso login --profile P`), no credentials, wrong region, and a missing stack or runtime (`ns onboard`). Throttling and other real transient errors are still retried.
