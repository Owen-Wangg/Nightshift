"""kr doctor: check every piece and say exactly what to fix."""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timezone

from .aws import login_hint, make_session
from .config import Config, KrError, State, config_dir, progress_stream
from .provisioning import describe_image, image_parameter, runtime_log_group

_failures = 0


def _report(level: str, what: str, fix: str | None = None) -> None:
    global _failures
    if level == "FAIL":
        _failures += 1
    print(f"[{level:<4}] {what}", flush=True)
    if fix:
        print(f"         fix: {fix}", flush=True)


def _days_until(expiry: str) -> int | None:
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S UTC"):
        try:
            when = datetime.strptime(expiry, fmt).replace(tzinfo=timezone.utc)
            return (when - datetime.now(timezone.utc)).days
        except ValueError:
            continue
    return None


def run_doctor(quick: bool) -> int:
    global _failures
    _failures = 0
    try:
        cfg = Config.load()
    except KrError as error:
        _report("FAIL", "Settings not found", str(error))
        return 1
    _report("ok", f"Settings: {config_dir() / 'config.json'} (developer {cfg.developer}, {cfg.region})")

    session = make_session(cfg.profile, cfg.region)
    try:
        arn = session.client("sts").get_caller_identity()["Arn"]
        _report("ok", f"AWS login: {arn}")
    except Exception as error:
        _report("FAIL", "AWS login", login_hint(error, cfg.profile) or str(error))
        return 1

    _report("ok" if shutil.which("git") else "FAIL", "git installed", None if shutil.which("git") else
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
            _report("ok", label)
        elif status in ("CREATING", "UPDATING"):  # a change is under way, usually after kr upgrade
            _report("warn", label, "Still changing. Wait a minute or two and run `kr doctor` again.")
        else:
            _report("FAIL", label, "Run `kr upgrade`, or `kr onboard` again if it keeps failing.")
    except Exception as error:
        _report("FAIL", "Runtime", f"{error}. Run `kr onboard` again.")

    try:
        latest = session.client("ssm").get_parameter(Name=image_parameter(cfg.prefix))["Parameter"]["Value"]
        if runtime_image and runtime_image != latest:
            _report("warn", f"Image: {describe_image(session, runtime_image)}; newer one available "
                            f"({describe_image(session, latest)})", "kr upgrade")
        elif runtime_image:
            _report("ok", f"Image: {describe_image(session, runtime_image)} (latest)")
    except Exception as error:
        _report("warn", f"Couldn't check for a newer image: {error}")

    try:
        s3 = session.client("s3")
        key = f"exchange/{cfg.developer}/doctor-{int(time.time())}"
        s3.put_object(Bucket=cfg.bucket, Key=key, Body=b"ok")
        s3.delete_object(Bucket=cfg.bucket, Key=key)
        _report("ok", f"Upload access to s3://{cfg.bucket}/exchange/{cfg.developer}/")
    except Exception as error:
        _report("FAIL", "Upload access for kr exec",
                f"{error}. Your AWS role needs s3:PutObject and s3:DeleteObject on that prefix.")

    _check_log_retention(session, cfg.runtime_arn)

    if quick:
        return _summary(quick=True)

    from .commands import KR_REMOTE, Context

    print("Checking the runtime itself (starts a short-lived session, about 10 seconds)...",
          file=progress_stream(), flush=True)
    try:
        ctx = Context()
        with ctx.tool_session() as remote:
            report = remote.run_json(f"{KR_REMOTE} doctor")
    except Exception as error:
        _report("FAIL", "Runtime session", login_hint(error, cfg.profile) or str(error))
        return _summary()

    _report("ok", f"Session: {report.get('cpus')} vCPU, {report.get('memory_gb')} GB, "
                  f"{report.get('node')}, {report.get('kiro_cli')}")
    _report("ok" if report.get("storage_mounted") else "FAIL", "Shared storage mounted at /mnt/s3files",
            None if report.get("storage_mounted") else "Check the developer stack's access point and runtime role.")
    _report("ok" if report.get("kiro_key") else "FAIL", "Kiro API key in Token Vault",
            None if report.get("kiro_key") else f"{report.get('kiro_key_error', '')} Run `kr keys`.".strip())
    if not report.get("github_token"):
        _report("FAIL", "GitHub token in Token Vault", f"{report.get('github_token_error', '')} Run `kr keys`.".strip())
    elif report.get("github_token_error"):
        _report("FAIL", f"GitHub token: {report['github_token_error']}", "Create a new token and run `kr keys`.")
    else:
        expires = report.get("github_token_expires")
        days = _days_until(expires) if expires else None
        if expires and days is None:
            _report("warn", f"GitHub token for {report.get('github_login')}: couldn't read its expiry date "
                            f"({expires!r})", "Check the expiry on github.com > Settings > Developer settings.")
        elif days is not None and days < 14:
            _report("warn", f"GitHub token ({report.get('github_login')}) expires in {days} days", "kr keys")
        else:
            _report("ok", f"GitHub token for {report.get('github_login')}" + (f", expires {expires}" if expires else ""))
    if report.get("github_login") and report["github_login"].lower() != cfg.github_user.lower():
        _report("warn", f"Token is for {report['github_login']} but kr is configured for {cfg.github_user}", "kr keys")

    state = State.load()
    if state.session_is_fresh(cfg.idle_timeout):
        _report("info", f"Session ...{state.session[-6:]} may still be running (billed while idle). End it: kr stop")
    return _summary()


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


def _summary(quick: bool = False) -> int:
    if _failures:
        print(f"\n{_failures} problem(s) found.", flush=True)
    elif quick:
        print("\nQuick checks passed. Keys, storage and the runtime session were not checked: "
              "run `kr doctor` for those.", flush=True)
    else:
        print("\nAll good.", flush=True)
    return 0 if _failures == 0 else 1
