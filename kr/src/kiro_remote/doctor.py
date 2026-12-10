"""kr doctor: check every piece and say exactly what to fix."""

from __future__ import annotations

import shlex
import shutil
import time
from datetime import datetime, timezone

from .aws import job_prefix, login_hint, make_session
from .config import Config, KrError, State, config_dir
from .output import say
from .provisioning import build_number, describe_image, image_parameter, runtime_log_group
from .sessions import _refuse_unreadable

_failures = 0  # only for _report calls made without a result; run_doctor counts in its own _Result


class _Result:
    """The problems found by one doctor run, so two runs never share a count."""

    def __init__(self) -> None:
        self.failures = 0


def _report(level: str, what: str, fix: str | None = None, result: _Result | None = None) -> None:
    global _failures
    if level == "FAIL":
        if result is not None:
            result.failures += 1
        else:
            _failures += 1
    print(f"[{level:<4}] {what}", flush=True)
    if fix:
        print(f"         fix: {fix}", flush=True)


def _days_until(expiry: str) -> int | None:
    # GitHub sends "2025-01-01 00:00:00 UTC" or, for some tokens, "2025-01-01 00:00:00 -0700".
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M:%S %z"):
        try:
            when = datetime.strptime(expiry.strip(), fmt)
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return (when - datetime.now(timezone.utc)).days
    return None


def _check_stack(session, stack: str, runtime_image: str | None, result: _Result | None = None) -> None:
    """Report the developer stack's state and the runtime's image against the stack's ImageUri parameter."""
    try:
        found = session.client("cloudformation").describe_stacks(StackName=stack)["Stacks"][0]
    except Exception as error:
        _report("warn", f"Couldn't read stack {stack}: {error}")
        return
    status = found["StackStatus"]
    target = next((p.get("ParameterValue") for p in found.get("Parameters", [])
                   if p["ParameterKey"] == "ImageUri"), None)
    label = f"Stack {stack}: {status} (runtime on {runtime_image or 'unknown'}, stack parameter {target or 'unknown'})"
    if status.endswith("_IN_PROGRESS"):
        _report("warn", label, "An update is still running, for example after `kr upgrade --no-wait`. "
                               "Wait, then run `kr doctor` again.")
    elif status == "UPDATE_ROLLBACK_COMPLETE":
        _report("warn", label, "The last update failed and was rolled back. Read the stack events in "
                               "CloudFormation, then run `kr upgrade` again.")
    elif status in ("ROLLBACK_COMPLETE", "CREATE_FAILED", "DELETE_COMPLETE"):
        _report("FAIL", label, "The first deploy failed and nothing is running. Read the stack events in "
                               "CloudFormation, then run `kr onboard` again (`kr upgrade` can't fix this).", result)
    elif status.endswith("FAILED"):
        _report("FAIL", label, "Read the stack events in CloudFormation. Run `kr upgrade`, or `kr onboard` "
                               "again if it keeps failing.", result)
    elif runtime_image and target and runtime_image != target:
        _report("warn", label, "The runtime isn't on the stack's image. Wait a minute, or run `kr upgrade`.")
    else:
        _report("ok", label)


def run_doctor(quick: bool, profile: str | None = None, region: str | None = None) -> int:
    """profile and region (kr doctor --profile/--region) override the saved ones."""
    result = _Result()

    def report(level: str, what: str, fix: str | None = None) -> None:
        _report(level, what, fix, result)

    try:
        cfg = Config.load()
    except KrError as error:
        report("FAIL", "Settings not found", str(error))
        return 1
    profile, region = profile or cfg.profile, region or cfg.region
    report("ok", f"Settings: {config_dir() / 'config.json'} (developer {cfg.developer}, {region})")

    session = make_session(profile, region)
    try:
        arn = session.client("sts").get_caller_identity()["Arn"]
        report("ok", f"AWS login: {arn}")
    except Exception as error:
        report("FAIL", "AWS login", login_hint(error, profile) or str(error))
        return 1

    report("ok" if shutil.which("git") else "FAIL", "git installed", None if shutil.which("git") else
            "Install git (needed for kr exec and to detect your repository).")

    runtime_image = None
    try:
        control = session.client("bedrock-agentcore-control")
        runtime = control.get_agent_runtime(agentRuntimeId=cfg.runtime_arn.rsplit("/", 1)[-1])
        runtime_image = runtime["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"]
        sizing = runtime.get("resourceConfigurations") or [{}]
        status = runtime["status"]
        label = f"Runtime {runtime['agentRuntimeName']}: {status}, {sizing[0].get('minimumMemoryInMiB', 'default')} MiB"
        if status == "READY":
            report("ok", label)
        elif status in ("CREATING", "UPDATING"):  # a change is under way, usually after kr upgrade
            report("warn", label, "Still changing. Wait a minute or two and run `kr doctor` again.")
        else:
            report("FAIL", label, "Run `kr upgrade`, or `kr onboard` again if it keeps failing.")
    except Exception as error:
        report("FAIL", "Runtime", login_hint(error, profile) or f"{error}. Run `kr onboard` again.")

    _check_stack(session, cfg.stack, runtime_image, result)

    try:
        latest = session.client("ssm").get_parameter(Name=image_parameter(cfg.prefix))["Parameter"]["Value"]
        if runtime_image and runtime_image != latest:
            mine, published = build_number(runtime_image), build_number(latest)
            shown = f"Image: {describe_image(session, runtime_image)}"
            if mine is not None and published is not None and runtime_image.rpartition(":")[0] != latest.rpartition(":")[0]:
                # Build numbers of different repositories can't be compared.
                report("info", f"{shown}; pinned (published image: {describe_image(session, latest)})",
                        "`kr upgrade` moves it to the published image.")
            elif mine is not None and published is not None and published > mine:
                report("warn", f"{shown}; newer one available ({describe_image(session, latest)})", "kr upgrade")
            elif mine is not None and published is not None and published < mine:
                report("info", f"{shown}; ahead of the published image ({describe_image(session, latest)})",
                        "Nothing to do. `kr upgrade` refuses to move back unless you pass --image.")
            elif mine is None or published is None:
                report("info", f"{shown}; pinned (published image: {describe_image(session, latest)})",
                        "`kr upgrade` moves it to the published image.")
            else:
                report("ok", f"{shown} (latest)")
        elif runtime_image:
            report("ok", f"Image: {describe_image(session, runtime_image)} (latest)")
    except Exception as error:
        report("warn", f"Couldn't check for a newer image: {error}")

    try:
        s3 = session.client("s3")
        key = f"exchange/{cfg.developer}/doctor-{int(time.time())}"
        s3.put_object(Bucket=cfg.bucket, Key=key, Body=b"ok")
        s3.delete_object(Bucket=cfg.bucket, Key=key)
        report("ok", f"Upload access to s3://{cfg.bucket}/exchange/{cfg.developer}/")
    except Exception as error:
        report("FAIL", "Upload access for kr exec",
                f"{error}. Your AWS role needs s3:PutObject and s3:DeleteObject on that prefix.")
    _check_results_read(session, cfg, report)

    _check_log_retention(session, cfg.runtime_arn)
    _check_malformed_sessions(report)

    if quick:
        return _summary(result, quick=True)

    from .commands import KR_REMOTE, Context

    say("Checking the runtime itself (starts a short-lived session, about 10 seconds)...")
    try:
        ctx = Context(profile, region)
        with ctx.tool_session() as remote:
            data = remote.run_json(f"{KR_REMOTE} doctor")
            claude_lines = _probe_claude(remote)
    except Exception as error:
        report("FAIL", "Runtime session", login_hint(error, profile) or str(error))
        return _summary(result)

    report("ok", f"Session: {data.get('cpus')} vCPU, {data.get('memory_gb')} GB, "
                  f"{data.get('node')}, {data.get('kiro_cli')}")
    _report_claude(claude_lines, report)
    report("ok" if data.get("storage_mounted") else "FAIL", "Shared storage mounted at /mnt/s3files",
            None if data.get("storage_mounted") else "Check the developer stack's access point and runtime role.")
    report("ok" if data.get("kiro_key") else "FAIL", "Kiro API key in Token Vault",
            None if data.get("kiro_key") else f"{data.get('kiro_key_error', '')} Run `kr keys`.".strip())
    if not data.get("github_token"):
        report("FAIL", "GitHub token in Token Vault", f"{data.get('github_token_error', '')} Run `kr keys`.".strip())
    elif data.get("github_token_error"):
        report("FAIL", f"GitHub token: {data['github_token_error']}", "Create a new token and run `kr keys`.")
    else:
        expires = data.get("github_token_expires")
        days = _days_until(expires) if expires else None
        if expires and days is None:
            report("warn", f"GitHub token for {data.get('github_login')}: couldn't read its expiry date "
                            f"({expires!r})", "Check the expiry on github.com > Settings > Developer settings.")
        elif days is not None and days < 0:
            report("FAIL", f"GitHub token ({data.get('github_login')}) expired {expires}",
                    "Create a new token and run `kr keys`.")
        elif days is not None and days < 14:
            report("warn", f"GitHub token ({data.get('github_login')}) expires in {days} days", "kr keys")
        else:
            report("ok", f"GitHub token for {data.get('github_login')}" + (f", expires {expires}" if expires else ""))
    if data.get("github_login") and data["github_login"].lower() != cfg.github_user.lower():
        report("warn", f"Token is for {data['github_login']} but kr is configured for {cfg.github_user}", "kr keys")

    state = State.load()
    try:
        _refuse_unreadable(state)
    except KrError as error:
        report("warn", f"Couldn't tell whether a session is still running: {error}")
        return _summary(result)
    if state.session_is_fresh(cfg.idle_timeout):
        report("info", f"Session ...{state.session[-6:]} may still be running (billed while idle). End it: kr stop")
    return _summary(result)


CLAUDE_DEFAULT_PROFILE = "us.anthropic.claude-sonnet-5-5"
_CLAUDE_PROBE = (
    'v=$(claude --version 2>/dev/null) || exit 0; echo "claude-version: $v"; '
    f'if o=$(aws bedrock get-inference-profile --region ca-central-1 --inference-profile-identifier '
    f'{CLAUDE_DEFAULT_PROFILE} --query status --output text 2>&1); '
    'then echo "claude-access: ok $o"; else echo "claude-access: fail $o" | head -c 400; fi'
)


def _probe_claude(remote) -> list[str]:
    """Ask the session about the claude engine. Any failure gives [], so old images and errors stay silent."""
    try:
        rc, out = remote.run(_CLAUDE_PROBE)
    except Exception:
        return []
    if rc != 0 or not isinstance(out, str):
        return []
    return [line.strip() for line in out.splitlines() if line.startswith("claude-")]


def _report_claude(lines: list[str], report) -> None:
    """Report the claude version and engine access. Never a FAIL: the claude engine is optional."""
    for line in lines:
        key, _, value = line.partition(": ")
        if key == "claude-version" and value:
            report("ok", f"Claude Code: {value}")
        elif key == "claude-access" and value.startswith("ok"):
            report("ok", f"Claude engine access: Bedrock profile {CLAUDE_DEFAULT_PROFILE} readable")
        elif key == "claude-access":
            report("warn", f"Claude engine access: {value[len('fail '):].strip() or 'denied'}",
                    "Needs the developer stack's bedrock permissions: `kr upgrade`, and Anthropic model access "
                    "enabled in the AWS account. kiro jobs are not affected.")


def _check_results_read(session, cfg: Config, report) -> None:
    """Job results are read back from the bucket (kr status, kr logs, kr fetch): probe that access."""
    prefix = job_prefix(cfg.developer)
    try:
        session.client("s3").list_objects_v2(Bucket=cfg.bucket, Prefix=prefix, MaxKeys=1)
        report("ok", f"Read access to job results in s3://{cfg.bucket}/{prefix}")
    except Exception as error:
        code = getattr(error, "response", {}).get("Error", {}).get("Code") if hasattr(error, "response") else None
        level = "FAIL" if code in ("AccessDenied", "AllAccessDisabled", "403") else "warn"
        report(level, "Read access to job results",
               f"{error}. Your AWS role needs s3:ListBucket and s3:GetObject on that prefix.")


def _check_malformed_sessions(report) -> None:
    """Warn (never fail) about tracked session ids AWS would reject. An unreadable file is reported later."""
    state = State.load()
    if state._unreadable:
        return
    bad = state.malformed_sessions()
    if bad:
        report("warn", "Tracked sessions AWS would reject: " + ", ".join(bad),
               "; ".join(f"kr stop --session {shlex.quote(session_id)}" for session_id in bad))


def _check_log_retention(session, runtime_arn: str) -> None:
    group = runtime_log_group(runtime_arn)
    try:
        logs = session.client("logs")
        found = [g for g in logs.describe_log_groups(logGroupNamePrefix=group)["logGroups"]
                 if g["logGroupName"] == group]
    except Exception as error:
        _report("info", f"Couldn't look at the runtime log group: {error}")
        return
    if found and not found[0].get("retentionInDays"):
        _report("warn", "Runtime logs are kept forever (and billed)", "kr upgrade sets 30-day retention")


def _summary(result: _Result, quick: bool = False) -> int:
    failures = result.failures
    if failures:
        print(f"\n{failures} problem(s) found.", flush=True)
    elif quick:
        print("\nQuick checks passed. Keys, storage and the runtime session were not checked: "
              "run `kr doctor` for those.", flush=True)
    else:
        print("\nAll good.", flush=True)
    return 0 if failures == 0 else 1
