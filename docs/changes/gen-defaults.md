### Changed
- Claude Code on Amazon Bedrock is now the default engine. `ns engine kiro` or `NS_ENGINE=kiro` switches back. Existing users who never saved an engine see a one-time notice on stderr. Old job records without an engine stay kiro.
- `ns onboard` asks which engines you want (default claude only) and skips the Kiro API key prompt when kiro is not wanted. `NS_ENGINES=claude,kiro` answers the question in automation, and `NS_KIRO_API_KEY` still works. Re-running onboard keeps the stored Kiro key (press Enter) and the saved engine. `ns keys` offers to add Kiro later.
- `ns doctor` reports per engine. The Kiro key line is a FAIL only when kiro is one of your engines, otherwise an info line says how to add it. The Claude lines (version, and one 1-token converse call on the default Bedrock profile) now come from `ns-remote doctor` with boto3, so they always appear on images that have Claude Code.
- Tests: `ns/tests/test_engine_defaults.py`.
