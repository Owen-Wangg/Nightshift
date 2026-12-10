### Changed
- Claude Code on Amazon Bedrock is now the default engine. `kr engine kiro` or `KR_ENGINE=kiro` switches back. Existing users who never saved an engine see a one-time notice on stderr. Old job records without an engine stay kiro.
- `kr onboard` asks which engines you want (default claude only) and skips the Kiro API key prompt when kiro is not wanted. `KR_ENGINES=claude,kiro` answers the question in automation, and `KR_KIRO_API_KEY` still works. Re-running onboard keeps the stored Kiro key (press Enter) and the saved engine. `kr keys` offers to add Kiro later.
- `kr doctor` reports per engine. The Kiro key line is a FAIL only when kiro is one of your engines, otherwise an info line says how to add it. The Claude lines (version, and one 1-token converse call on the default Bedrock profile) now come from `kr-remote doctor` with boto3, so they always appear on images that have Claude Code.
- Tests: `kr/tests/test_engine_defaults.py`.
