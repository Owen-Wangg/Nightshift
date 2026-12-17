"""ns doctor: check every piece and say exactly what to fix."""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .aws import job_prefix, login_hint, make_session
from .config import CLAUDE_MODELS, Config, NsError, State, config_dir, developer_engines
from .output import say
from .provisioning import build_number, describe_image, image_parameter, runtime_log_group
from .sessions import _refuse_unreadable

_failures = 0  # only for _report calls made without a result; run_doctor counts in its own _Result


class _Result:
    """The problems found by one doctor run, so two runs never share a count."""

    def __init__(self, buffered: bool = False) -> None:
        self.failures = 0
        self.first_fix: str | None = None  # the fix of the first FAIL, repeated at the end
        # buffered: lines are kept (level, what, fix) instead of printed, so checks can run in threads
        self.lines: list[tuple[str, str, str | None]] | None = [] if buffered else None


def _report(level: str, what: str, fix: str | None = None, result: _Result | None = None) -> None:
    global _failures
    if level == "FAIL":
        if result is not None:
            result.failures += 1
            if result.first_fix is None and fix:
                result.first_fix = fix
        else:
            _failures += 1
    if result is not None and result.lines is not None:
        result.lines.append((level, what, fix))
        return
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


def _check_stack(session, stack: str, runtime_image: str | None, result: _Result | None = None) -> dict[str, str]:
    """Report the developer stack's state and the runtime's image against the stack's ImageUri parameter.

    Returns the stack's parameters ({} when it can't be read)."""
    try:
        found = session.client("cloudformation").describe_stacks(StackName=stack)["Stacks"][0]
    except Exception as error:
        if "does not exist" in str(error):
            _report("FAIL", f"Stack {stack} not found", "Run `ns onboard` to create it.", result)
        else:
            _report("warn", f"Couldn't read stack {stack}: {error}", "Run `ns doctor` again.", result)
        return {}
    values = {p["ParameterKey"]: p.get("ParameterValue", "") for p in found.get("Parameters", [])}
    status = found["StackStatus"]
    target = next((p.get("ParameterValue") for p in found.get("Parameters", [])
                   if p["ParameterKey"] == "ImageUri"), None)
    label = f"Stack {stack}: {status} (runtime on {runtime_image or 'unknown'}, stack parameter {target or 'unknown'})"
    if status.endswith("_IN_PROGRESS"):
        _report("warn", label, "An update is still running, for example after `ns upgrade --no-wait`. "
                               "Wait, then run `ns doctor` again.", result)
    elif status == "UPDATE_ROLLBACK_COMPLETE":
        _report("warn", label, "The last update failed and was rolled back. Read the stack events in "
                               "CloudFormation, then run `ns upgrade` again.", result)
    elif status in ("ROLLBACK_COMPLETE", "CREATE_FAILED", "DELETE_COMPLETE"):
        _report("FAIL", label, "The first deploy failed and nothing is running. Read the stack events in "
                               "CloudFormation, then run `ns onboard` again (`ns upgrade` can't fix this).", result)
    elif status.endswith("FAILED"):
        _report("FAIL", label, "Read the stack events in CloudFormation. Run `ns upgrade`, or `ns onboard` "
                               "again if it keeps failing.", result)
    elif runtime_image and target and runtime_image != target:
        _report("warn", label, "The runtime isn't on the stack's image. Wait a minute, or run `ns upgrade`.", result)
    else:
        _report("ok", label, None, result)
    try:
        budget_off = float(values.get("MonthlyBudgetUsd", "0") or 0) == 0
    except ValueError:
        budget_off = False
    if budget_off and "MonthlyBudgetUsd" in values:
        _report("info", "No monthly budget alert is set (MonthlyBudgetUsd is 0)",
                "Run `ns upgrade --monthly-budget <USD> --budget-email you@example.com`.", result)
    return values


class _LockedSession:
    """boto3 sessions aren't thread safe when creating clients; clients are. Create them one at a time."""

    def __init__(self, session) -> None:
        self._session = session
        self._lock = threading.Lock()
        self._clients: dict[str, object] = {}

    def client(self, name: str, *args, **kwargs):
        with self._lock:
            if args or kwargs:
                return self._session.client(name, *args, **kwargs)
            if name not in self._clients:
                self._clients[name] = self._session.client(name)
            return self._clients[name]

    def __getattr__(self, name: str):
        return getattr(self._session, name)


def _run_checks(session, cfg: Config, profile: str | None, result: _Result) -> dict[str, str]:
    """The AWS checks after login, run in a thread pool; their lines print in the fixed order
    runtime, stack, image, upload, read, logs. Returns the stack's parameters."""
    shared = _LockedSession(session)
    images: dict[str, str] = {}
    images_lock = threading.Lock()

    def describe(uri: str) -> str:  # one ECR call per image per run
        with images_lock:
            if uri in images:
                return images[uri]
        text = describe_image(shared, uri)
        with images_lock:
            images[uri] = text
        return text

    def buffered(fn):
        out = _Result(buffered=True)
        value = None
        try:
            value = fn(out, lambda level, what, fix=None: _report(level, what, fix, out))
        except Exception as error:  # a bug in one check must not hide the others
            out.lines.append(("FAIL", f"Internal error in a doctor check: {error!r}", None))
            out.failures += 1
        return out, value

    def published_image():
        try:
            return shared.client("ssm").get_parameter(Name=image_parameter(cfg.prefix))["Parameter"]["Value"], None
        except Exception as error:
            return None, error

    def runtime_stack_image(out, report):
        runtime_image = None
        try:
            control = shared.client("bedrock-agentcore-control")
            runtime = control.get_agent_runtime(agentRuntimeId=cfg.runtime_arn.rsplit("/", 1)[-1])
            runtime_image = runtime["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"]
            sizing = runtime.get("resourceConfigurations") or [{}]
            status = runtime["status"]
            label = (f"Runtime {runtime['agentRuntimeName']}: {status}, "
                     f"{sizing[0].get('minimumMemoryInMiB', 'default')} MiB")
            if status == "READY":
                report("ok", label)
            elif status in ("CREATING", "UPDATING"):  # a change is under way, usually after ns upgrade
                report("warn", label, "Still changing. Wait a minute or two and run `ns doctor` again.")
            else:
                report("FAIL", label, "Run `ns upgrade`, or `ns onboard` again if it keeps failing.")
        except Exception as error:
            report("FAIL", "Runtime", login_hint(error, profile) or f"{error}. Run `ns onboard` again.")

        params = _check_stack(shared, cfg.stack, runtime_image, out)

        try:
            latest, error = ssm_future.result()
            if error is not None:
                raise error
            _report_image(report, runtime_image, latest, describe)
        except Exception as error:
            report("warn", f"Couldn't check for a newer image: {error}")
        return params

    def upload(out, report):
        try:
            s3 = shared.client("s3")
            key = f"exchange/{cfg.developer}/doctor-{int(time.time())}"
            s3.put_object(Bucket=cfg.bucket, Key=key, Body=b"ok")
            s3.delete_object(Bucket=cfg.bucket, Key=key)
            report("ok", f"Upload access to s3://{cfg.bucket}/exchange/{cfg.developer}/")
        except Exception as error:
            report("FAIL", "Upload access for ns exec", login_hint(error, profile) or
                   f"{error}. Ask an AWS admin for s3:PutObject and s3:DeleteObject on that prefix, "
                   "then run `ns doctor`.")

    with ThreadPoolExecutor(max_workers=5) as pool:
        ssm_future = pool.submit(published_image)
        futures = [pool.submit(buffered, runtime_stack_image), pool.submit(buffered, upload),
                   pool.submit(buffered, lambda out, report: _check_results_read(shared, cfg, report)),
                   pool.submit(buffered, lambda out, report: _check_log_retention(shared, cfg.runtime_arn, out)),
                   pool.submit(buffered, lambda out, report: _check_cost_alerts(shared, cfg, report))]
        outcomes = [f.result() for f in futures]
    for out, _ in outcomes:
        for level, what, fix in out.lines:
            _report(level, what, fix, result)
    return outcomes[0][1] or {}


def _report_image(report, runtime_image: str | None, latest: str, describe) -> None:
    if runtime_image and runtime_image != latest:
        mine, published = build_number(runtime_image), build_number(latest)
        shown = f"Image: {describe(runtime_image)}"
        if mine is not None and published is not None and runtime_image.rpartition(":")[0] != latest.rpartition(":")[0]:
            # Build numbers of different repositories can't be compared.
            report("info", f"{shown}; pinned (published image: {describe(latest)})",
                   "`ns upgrade` moves it to the published image.")
        elif mine is not None and published is not None and published > mine:
            report("warn", f"{shown}; newer one available ({describe(latest)})", "ns upgrade")
        elif mine is not None and published is not None and published < mine:
            report("info", f"{shown}; ahead of the published image ({describe(latest)})",
                   "Nothing to do. `ns upgrade` refuses to move back unless you pass --image.")
        elif mine is None or published is None:
            report("info", f"{shown}; pinned (published image: {describe(latest)})",
                   "`ns upgrade` moves it to the published image.")
        else:
            report("ok", f"{shown} (latest)")
    elif runtime_image:
        report("ok", f"Image: {describe(runtime_image)} (latest)")


def _end_temporary(box: dict) -> None:
    """Stop the short-lived session the probe started (not a session of yours that was already up). Never raises."""
    remote, ctx = box.get("remote"), box.get("ctx")
    if remote is None or ctx is None or remote.session_id == box.get("before"):
        return
    with contextlib.suppress(Exception):  # best effort; the idle timeout ends it anyway
        if getattr(remote, "_woken", False):
            remote.stop()
        ctx.state.forget_session(remote.session_id)
        ctx.state.save()


def _start_runtime_probe(profile: str | None, region: str | None):
    """Start the runtime check on a thread. Returns a function that waits for it and gives (data, error)."""
    from .commands import NS_REMOTE, Context

    box: dict = {}

    def work() -> None:
        try:
            ctx = Context(profile, region)
            box["ctx"], box["before"] = ctx, getattr(getattr(ctx, "state", None), "session", None)
            with ctx.tool_session() as remote:
                box["remote"] = remote
                box["data"] = remote.run_json(f"{NS_REMOTE} doctor")
        except BaseException as error:  # reported as a FAIL line by the caller
            box["error"] = error

    thread = threading.Thread(target=work, name="ns-doctor-runtime", daemon=True)
    thread.start()

    def join():
        try:
            while thread.is_alive():  # short slices: an untimed join ignores Ctrl+C on Windows
                thread.join(0.2)
        except BaseException:
            _end_temporary(box)  # the worker is a daemon thread: its own `finally` may never run
            raise
        return box.get("data"), box.get("error")

    join.cancel = lambda: _end_temporary(box)  # type: ignore[attr-defined]
    return join


def settings_folder_line() -> str:
    """Which settings folder is in use and, when it is the legacy one, how to migrate."""
    from .config import legacy_config_dir

    folder = config_dir()
    line = f"Settings folder: {folder}"
    if not os.environ.get("NS_CONFIG_DIR") and folder == legacy_config_dir():
        line += " (using legacy ~/.kiro-remote, run `ns migrate`; it is a dry run, then `ns migrate --apply`)"
    return line


def _doctor_before_onboarding(profile: str | None, region: str | None, result: _Result, prefix: str = "ns") -> int:
    """No settings yet: check what `ns onboard` needs (git, AWS CLI, AWS login, Region, the shared base stack)
    and end with the next command."""
    from .provisioning import base_stack, check_region, stack_outputs

    def report(level: str, what: str, fix: str | None = None) -> None:
        _report(level, what, fix, result)

    say("ns isn't set up on this machine yet. Checking what `ns onboard` needs.")
    has_git = bool(shutil.which("git"))
    report("ok" if has_git else "FAIL", "git installed", None if has_git else
           "Install git (ns exec and ns run need it), then run `ns doctor`. macOS: `xcode-select --install`.")
    has_aws = bool(shutil.which("aws"))
    report("ok" if has_aws else "warn", "AWS CLI installed", None if has_aws else
           "Install AWS CLI v2 (needed for `aws sso login`; not needed if you use access keys).")

    base_visible = False
    try:
        session = make_session(profile, region)
        arn = session.client("sts").get_caller_identity()["Arn"]
        report("ok", f"AWS login: {arn}")
    except Exception as error:
        report("FAIL", "AWS login", login_hint(error, profile) or str(error))
        session = None
    if session is not None:
        try:
            check_region(session.region_name)
            report("ok", f"AWS Region: {session.region_name}")
        except NsError as error:
            report("FAIL", "AWS Region", f"{error} Run `ns onboard --region <Region>` with a supported Region.")
        else:
            try:
                stack_outputs(session, base_stack(prefix))
                base_visible = True
                report("ok", f"Shared base stack {base_stack(prefix)} is visible in {session.region_name}")
            except NsError as error:
                if "doesn't exist" in str(error):
                    report("info", f"Shared base stack {base_stack(prefix)} not found in {session.region_name}")
                else:
                    report("warn", f"Couldn't read the base stack {base_stack(prefix)}: {error}",
                           "Check that your AWS role can read CloudFormation, then run `ns doctor` again.")
            except Exception as error:
                report("warn", f"Couldn't read the base stack {base_stack(prefix)}: {error}",
                       login_hint(error, profile) or "Run `ns doctor` again.")
    if result.failures:
        print(f"\n{result.failures} problem(s) found.", flush=True)
        if result.first_fix:
            print(f"Fix this first: {result.first_fix}", flush=True)
        return 1
    if base_visible:
        print("\nNext: ns onboard", flush=True)
    else:
        print("\nNext: if you are the lead (or working alone), run `ns admin deploy-base`, then "
              "`ns admin build-image`, then `ns onboard`. Otherwise ask your lead to do the first two, "
              "then run `ns onboard`.", flush=True)
    return 0


def run_doctor(quick: bool, profile: str | None = None, region: str | None = None) -> int:
    """profile and region (ns doctor --profile/--region) override the saved ones."""
    result = _Result()

    def report(level: str, what: str, fix: str | None = None) -> None:
        _report(level, what, fix, result)

    try:
        cfg = Config.load()
    except NsError as error:
        if (config_dir() / "config.json").exists():  # saved but unreadable: say what is wrong
            report("FAIL", "Settings can't be used", str(error))
            return _summary(result)
        return _doctor_before_onboarding(profile, region, result)
    profile, region = profile or cfg.profile, region or cfg.region
    report("ok", f"Settings: {config_dir() / 'config.json'} (developer {cfg.developer}, {region})")
    report("info", settings_folder_line())

    session = make_session(profile, region)
    try:
        arn = session.client("sts").get_caller_identity()["Arn"]
        report("ok", f"AWS login: {arn}")
    except Exception as error:
        report("FAIL", "AWS login", login_hint(error, profile) or str(error))
        return 1

    report("ok" if shutil.which("git") else "FAIL", "git installed", None if shutil.which("git") else
            "Install git (ns exec needs it), then run `ns doctor`. macOS: `xcode-select --install`.")

    # The runtime check boots a microVM (about 10 s) and does not depend on the AWS checks: start it now that the
    # login works (a failed login never boots one) and join it after them. Output order is unchanged.
    probe = None if quick else _start_runtime_probe(profile, region)
    try:
        stack_params = _run_checks(session, cfg, profile, result)
        _check_malformed_sessions(report)
    except BaseException:  # Ctrl+C or an error while the probe runs: end its short-lived session
        if probe is not None:
            probe.cancel()
        raise

    if probe is None:
        return _summary(result, quick=True)

    say("Checking the runtime itself (starts a short-lived session, about 10 seconds)...")
    data, error = probe()
    if error is not None:
        report("FAIL", "Runtime session", login_hint(error, profile) or f"{error}. Run `ns doctor` again.")
        return _summary(result)

    report("ok", f"Session: {data.get('cpus')} vCPU, {data.get('memory_gb')} GB, "
                  f"{data.get('node')}, {data.get('kiro_cli')}")
    engines = developer_engines(cfg)
    _report_claude(data, engines, report, stack_params)
    report("ok" if data.get("storage_mounted") else "FAIL", "Shared storage mounted at /mnt/s3files",
            None if data.get("storage_mounted") else "Run `ns upgrade`; if it still fails, check the developer stack's access point and runtime role.")
    _report_kiro_key(data, engines, report)
    if not data.get("github_token"):
        report("FAIL", f"GitHub token (github-pat in Token Vault): {data.get('github_token_error') or 'not found'}",
               "Run `ns keys` and paste a GitHub token.")
    elif data.get("github_token_error"):
        problem = data["github_token_error"]
        if "couldn't reach" in problem:  # GitHub or the runtime's network, not the token
            report("warn", f"GitHub token: {problem}", "Run `ns doctor` again in a minute.")
        else:
            report("FAIL", f"GitHub token: {problem}",
                   "Create a new token at github.com/settings/tokens, then run `ns keys`.")
    else:
        expires = data.get("github_token_expires")
        days = _days_until(expires) if expires else None
        if expires and days is None:
            report("warn", f"GitHub token for {data.get('github_login')}: couldn't read its expiry date "
                            f"({expires!r})", "Run `ns keys` to store a fresh token.")
        elif days is not None and days < 0:
            report("FAIL", f"GitHub token ({data.get('github_login')}) expired {expires}",
                    "Create a new token at github.com/settings/tokens, then run `ns keys`.")
        elif days is not None and days < 14:
            report("warn", f"GitHub token ({data.get('github_login')}) expires in {days} days", "ns keys")
        else:
            report("ok", f"GitHub token for {data.get('github_login')}" + (f", expires {expires}" if expires else ""))
    if data.get("github_login") and data["github_login"].lower() != cfg.github_user.lower():
        report("warn", f"Token is for {data['github_login']} but ns is configured for {cfg.github_user}",
               "Run `ns keys` with a token for that account.")

    state = State.load()
    try:
        _refuse_unreadable(state)
    except NsError as error:
        report("warn", f"Couldn't tell whether a session is still running: {error}")
        return _summary(result)
    if state.session_is_fresh(cfg.idle_timeout):
        report("info", f"Session ...{state.session[-6:]} may still be running (billed while idle). End it: ns stop")
    return _summary(result)


CLAUDE_DEFAULT_PROFILE = CLAUDE_MODELS["sonnet"]


_RETRY_LATER = {"ThrottlingException", "TooManyRequestsException", "ServiceUnavailableException",
                "ModelTimeoutException", "InternalServerException", "ModelNotReadyException"}
_NETWORK = {"ReadTimeoutError", "ConnectTimeoutError", "EndpointConnectionError", "ConnectionError",
            "ConnectionClosedError", "SSLError", "ProxyConnectionError"}


def _bedrock_advice(code: str, profile: str, region: str, kiro: bool = False) -> tuple[bool, str]:
    """(transient, advice) for a Bedrock error code from the runtime's one-token request.

    kiro: the developer has set up Kiro, so the advice may say Kiro jobs are not affected."""
    unaffected = " Kiro jobs are not affected." if kiro else ""
    if code in _RETRY_LATER:
        return True, "Bedrock is throttling or busy. Run `ns doctor` again in a minute."
    if code in _NETWORK:
        return True, (f"The runtime couldn't reach Bedrock in {region} ({code}). Check the stack's network "
                      "(NAT gateway) and run `ns doctor` again.")
    if code in ("ResourceNotFoundException", "ValidationException"):
        return False, (f"Model or inference profile {profile} wasn't found in {region}. An AWS admin should "
                       "check that the Region has the model and the profile prefix is right (stack "
                       "parameters BedrockRegion and BedrockProfilePrefix).")
    if code.startswith("AccessDenied") or "Unauthorized" in code:
        return False, (f"Enable the Anthropic models: in the AWS console open Bedrock > Model access (Region "
                       f"{region}), request access, then run `ns doctor` again. If that is already done, run "
                       "`ns upgrade` for the runtime role's Bedrock permissions. If you can't change it, ask an "
                       f"AWS admin.{unaffected}")
    return False, (f"Unexpected Bedrock error ({code}). Run `ns doctor` again; if it repeats, ask an AWS admin "
                   f"to check model access.{unaffected}")


def _report_claude(data: dict, engines: tuple[str, ...], report, stack_params: dict[str, str] | None = None) -> None:
    """The claude engine: binary, version and Bedrock access for the default profile (from ns-remote doctor).

    FAIL only when claude is one of the developer's engines; otherwise an info line saying how to add it.
    stack_params (the developer stack's parameters) give the Bedrock Region and profile prefix in use."""
    wanted = "claude" in engines
    bad = "FAIL" if wanted else "info"
    stack_params = stack_params or {}
    region = stack_params.get("BedrockRegion") or "ca-central-1"
    prefix = stack_params.get("BedrockProfilePrefix")
    if "claude_version" not in data:
        # Images before build 47 don't report on claude at all.
        report(bad, "Claude engine: this runtime image doesn't report on Claude Code",
               "Run `ns upgrade` to get an image with the claude engine.")
        return
    if not data["claude_version"]:
        if data.get("claude_version_error"):
            report(bad, f"Claude engine: `claude --version` failed ({data['claude_version_error']})",
                   "Run `ns doctor` again. If it repeats, run `ns upgrade` or ask for the runtime logs.")
        else:
            report(bad, "Claude engine: Claude Code is not installed in the runtime image",
                   "Run `ns upgrade` to move to the latest image."
                   + (" Kiro jobs are not affected." if "kiro" in engines else ""))
        return
    report("ok", f"Claude engine: Claude Code {data['claude_version']}")
    profile = data.get("claude_profile") or CLAUDE_DEFAULT_PROFILE
    if prefix and profile.partition(".")[0] != prefix and "." in profile:
        profile = f"{prefix}.{profile.partition('.')[2]}"
    if data.get("claude_access"):
        report("ok", f"Claude engine access: Bedrock profile {profile} in {region} answered a one-token request")
    else:
        code = data.get("claude_access_error") or "no answer"
        transient, advice = _bedrock_advice(code, profile, region, "kiro" in engines)
        report("warn" if transient else bad, f"Claude engine access: Bedrock profile {profile} in {region} "
               f"not usable ({code})", advice)


def _report_kiro_key(data: dict, engines: tuple[str, ...], report) -> None:
    if "kiro" not in engines:
        report("info", "Kiro engine: not set up (no Kiro API key needed for claude)",
               "To add it, run `ns keys` and answer y to the Kiro question.")
    elif data.get("kiro_key"):
        report("ok", "Kiro engine: API key in Token Vault")
    else:
        why = data.get("kiro_key_error")
        report("FAIL", "Kiro API key (kiro-api-key in Token Vault) is missing or can't be read"
               + (f" ({why})" if why else ""),
               "Run `ns keys` and paste a new Kiro API key from app.kiro.dev, or use only claude: "
               "`ns engine claude`.")


def _check_results_read(session, cfg: Config, report) -> None:
    """Job results are read back from the bucket (ns status, ns logs, ns fetch): probe that access."""
    prefix = job_prefix(cfg.developer)
    try:
        session.client("s3").list_objects_v2(Bucket=cfg.bucket, Prefix=prefix, MaxKeys=1)
        report("ok", f"Read access to job results in s3://{cfg.bucket}/{prefix}")
    except Exception as error:
        code = getattr(error, "response", {}).get("Error", {}).get("Code") if hasattr(error, "response") else None
        level = "FAIL" if code in ("AccessDenied", "AllAccessDisabled", "403") else "warn"
        report(level, "Read access to job results", login_hint(error, cfg.profile) or
               f"{error}. Ask an AWS admin for s3:ListBucket and s3:GetObject on that prefix, "
               "then run `ns doctor`.")


def _check_cost_alerts(session, cfg: Config, report) -> None:
    """Warn when the Owner cost allocation tag is inactive (the budget then reads 0 USD) and when the alarm
    email subscription is still pending. Stays quiet when the stack has no alert topic or AWS says no."""
    try:
        topic = session.client("cloudformation").describe_stack_resource(
            StackName=cfg.stack, LogicalResourceId="CostAlertTopic")["StackResourceDetail"]["PhysicalResourceId"]
    except Exception:
        return  # no cost guardrails in this stack, or no permission: nothing to check
    with contextlib.suppress(Exception):  # no Billing permission: stay quiet
        inactive = session.client("ce", region_name="us-east-1").list_cost_allocation_tags(
            Status="Inactive", TagKeys=["Owner"]).get("CostAllocationTags") or []
        if inactive:
            report("warn", "The Owner cost allocation tag is not active, so the monthly budget reads 0 USD",
                   "Ask the AWS payer account admin to activate it: Billing and Cost Management > Cost "
                   "allocation tags > Owner > Activate. It can take 24 hours to take effect.")
    with contextlib.suppress(Exception):
        subs = session.client("sns").list_subscriptions_by_topic(TopicArn=topic).get("Subscriptions") or []
        pending = [x for x in subs if x.get("SubscriptionArn") == "PendingConfirmation"]
        if pending:
            who = ", ".join(x.get("Endpoint", "?") for x in pending)
            report("warn", f"Cost alarm email {who} is not confirmed yet, so the hourly alarm can't reach you",
                   "Open the email from AWS Notifications and click Confirm subscription.")


def _check_malformed_sessions(report) -> None:
    """Warn (never fail) about tracked session ids AWS would reject. An unreadable file is reported later."""
    state = State.load()
    if state._unreadable:
        return
    bad = state.malformed_sessions()
    if bad:
        report("warn", "Tracked sessions AWS would reject: " + ", ".join(bad),
               "; ".join(f"ns stop --session {shlex.quote(session_id)}" for session_id in bad))


def _check_log_retention(session, runtime_arn: str, result: _Result | None = None) -> None:
    group = runtime_log_group(runtime_arn)
    try:
        logs = session.client("logs")
        found = [g for g in logs.describe_log_groups(logGroupNamePrefix=group)["logGroups"]
                 if g["logGroupName"] == group]
    except Exception as error:
        _report("info", f"Couldn't look at the runtime log group: {error}", None, result)
        return
    if found and not found[0].get("retentionInDays"):
        _report("warn", "Runtime logs are kept forever (and billed)", "Run `ns upgrade` to set 30-day retention.", result)


NEXT_EXEC = 'Next: ns exec "npm test" (from a git repository), or ns run "Explain what this repository does"'


def _summary(result: _Result, quick: bool = False) -> int:
    failures = result.failures
    if failures:
        print(f"\n{failures} problem(s) found.", flush=True)
        if result.first_fix:
            print(f"Fix this first: {result.first_fix}", flush=True)
    elif quick:
        print("\nQuick checks passed. Keys, storage and the runtime session were not checked: "
              "run `ns doctor` for those.", flush=True)
        print(NEXT_EXEC, flush=True)
    else:
        print("\nAll good.", flush=True)
        print(NEXT_EXEC, flush=True)
    return 0 if failures == 0 else 1
