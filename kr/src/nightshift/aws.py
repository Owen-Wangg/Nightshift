"""AWS sessions and friendly credential errors."""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import boto3
    from botocore.config import Config as BotoConfig

# boto3, botocore and the AgentCore SDK are imported on first use. Two threads that import them for the first time
# at once can deadlock on each other's module locks (bedrock_agentcore imports boto3), and Python then hands one of
# them a half-initialized module ("module 'boto3' has no attribute 'Session'"). Every first import goes through
# load_sdk, which does the whole chain under one lock.
_SDK_LOCK = threading.RLock()
_sdk_loaded: set[str] = set()


def load_sdk(runtime: bool = False) -> None:
    """Import boto3 and botocore (and with runtime, the AgentCore runtime and shell SDK) once, under one lock."""
    want = "runtime" if runtime else "core"
    if want in _sdk_loaded:
        return
    with _SDK_LOCK:
        import boto3  # noqa: F401
        import botocore.config
        import botocore.exceptions
        import botocore.session  # noqa: F401

        _sdk_loaded.add("core")
        if runtime:
            import bedrock_agentcore.runtime
            import bedrock_agentcore.runtime.shell  # noqa: F401

            _sdk_loaded.add("runtime")

# botocore's defaults (60 s connect, 60 s read, several retries) can leave kr silent for
# many minutes on a bad connection. Fail within about a minute instead and say why.
# https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html
# boto3 is imported on first use: `kr --help` and the other commands that never touch AWS do not pay for it.
_client_config: BotoConfig | None = None


def client_config() -> BotoConfig:
    """The shared client config, built on first use."""
    global _client_config
    if _client_config is None:
        load_sdk()
        from botocore.config import Config as BotoConfig

        # One pool connection per parallel read (POLL_WORKERS jobs x 3 reads, REPORT_WORKERS logs): botocore's
        # default of 10 discards connections ("Connection pool is full") and pays a new TLS handshake for each.
        _client_config = BotoConfig(connect_timeout=5, read_timeout=60, max_pool_connections=32,
                                    retries={"mode": "standard", "total_max_attempts": 3})
    return _client_config


def __getattr__(name: str):  # aws.CLIENT_CONFIG keeps working, built on first access
    if name == "CLIENT_CONFIG":
        return client_config()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def make_session(profile: str | None, region: str | None) -> boto3.Session:
    """A boto3 session. AWS_PROFILE in the environment wins over the configured profile."""
    load_sdk()
    import boto3
    import botocore.session

    profile = os.environ.get("AWS_PROFILE") or profile
    core = botocore.session.Session(profile=profile)
    # Every client merges its own config (if any) over this one.
    core.set_default_client_config(client_config())
    return boto3.Session(botocore_session=core, region_name=region)


HEARTBEAT_STALE_SECONDS = 90  # same threshold as job_state() in kiro/kr-remote


HEARTBEAT_LIVE_NAME = "heartbeat-live"  # put to S3 by kr-remote every 60 s; the mount's "heartbeat" file arrives late


EXIT_CODE_LIVE_NAME = "exit_code-live"  # put to S3 by kr-remote when a job ends; the mount's "exit_code" arrives late


POLL_FIRST_SECONDS = 3.0  # first wait between polls of kr fan; a job that ends soon is noticed within a few seconds
QUICK_POLL_FIRST_SECONDS = 1.0  # the same for kr wait and kr flow, which are usually started for a short job
POLL_WORKERS = 8  # parallel S3 reads per poll


def poll_delay(attempt: int, cap: float, first: float = POLL_FIRST_SECONDS) -> float:
    """Seconds to wait after poll number `attempt` (0 is the first): first, first, 2*first ... up to cap."""
    return min(cap, first * 2 ** min(10, max(0, attempt - 1)))


def parallel_map(fn, items: list, workers: int = POLL_WORKERS) -> list:
    """[fn(item) ...] in order, run on a small thread pool. An exception from fn is returned in its slot, not raised."""
    def call(item):
        try:
            return fn(item)
        except Exception as error:  # noqa: BLE001 - the caller decides which errors count
            return error

    if len(items) < 2:
        return [call(item) for item in items]
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(min(workers, len(items)))
    try:
        futures = [pool.submit(call, item) for item in items]
        wait_polling(futures)
        results = [f.result() for f in futures]
    except BaseException:  # Ctrl+C: do not wait for reads that are still running, they end on their own
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown()
    return results


INTERRUPT_POLL_SECONDS = 0.2


def wait_polling(futures, poll: float = INTERRUPT_POLL_SECONDS) -> None:
    """Block until every future is done, in short slices. A lock wait with no timeout cannot be interrupted by
    Ctrl+C on Windows; a timed one can, on every OS."""
    from concurrent.futures import wait

    pending = set(futures)
    while pending:
        done, pending = wait(pending, timeout=poll)
        for future in done:  # a Ctrl+C (or exit) that ended a worker is raised now, not after the other reads
            error = future.exception()
            if error is not None and not isinstance(error, Exception):
                raise error


def start_daemon(fn):
    """Run fn() on a daemon thread; returns a Future. Unlike a pool thread it never holds up interpreter exit."""
    from concurrent.futures import Future

    future: Future = Future()

    def body() -> None:
        try:
            future.set_result(fn())
        except BaseException as error:  # noqa: BLE001 - handed to whoever reads the future
            future.set_exception(error)

    threading.Thread(target=body, daemon=True).start()
    return future


def read_exit_code(get, prefix: str) -> tuple[str, float | None]:
    """(text, LastModified as epoch seconds or None) of the job's exit code at prefix: exit_code-live first,
    then the mount's exit_code file (older runtimes, and the file that arrives after the job). get(key)
    returns (text, modified) or (None, None) when the object is missing. ("", None) when neither holds a code."""
    names = [EXIT_CODE_LIVE_NAME, "exit_code"]
    for result in parallel_map(lambda name: get(prefix + name), names):  # both at once; live is preferred
        if isinstance(result, BaseException):  # as before: an error counts only when that read was reached
            raise result
        text, modified = result
        if text and text.strip():
            return text.strip(), modified
    return "", None


def parse_beat(text: str | None) -> int | None:
    """A heartbeat object's unix time, or None when it is missing or not a number."""
    try:
        return int((text or "").strip())
    except ValueError:
        return None


def read_beat(get, prefix: str) -> int | None:
    """Last heartbeat of the job at prefix, from heartbeat-live and, when that is missing or unreadable, the
    mount's heartbeat file (older runtimes, and the file that arrives after the job). get(key) returns the
    object's text or None. None when neither holds a time."""
    for name in (HEARTBEAT_LIVE_NAME, "heartbeat"):
        beat = parse_beat(get(prefix + name))
        if beat is not None:
            return beat
    return None


def job_prefix(developer: str, job_id: str | None = None) -> str:
    """Where the runtime syncs job folders in the bucket: agents/users/<developer>/jobs/[<job_id>/]."""
    base = f"agents/users/{developer}/jobs/"
    return f"{base}{job_id}/" if job_id else base


NETWORK_HINT = ("AWS could not be reached ({error}). You may be offline: check your internet connection or VPN and try again. "
                "Jobs that already started keep running; check them with `ns status`.")
ONBOARD_HINT = "The ns stack or runtime was not found in this account and region. Run: ns onboard"


def _profile_is_sso(profile: str) -> bool:
    """False only when ~/.aws/config has this profile and it uses access keys; an SSO or unknown profile gets
    the SSO hint (sso_session or sso_start_url in the profile)."""
    import botocore.session

    try:
        found = botocore.session.Session().full_config.get("profiles", {}).get(profile) or {}
    except Exception:  # noqa: BLE001 - only a hint
        return True
    return not found or "sso_session" in found or "sso_start_url" in found


def _available_profiles() -> list[str]:
    import botocore.session

    try:
        return sorted(botocore.session.Session().available_profiles)
    except Exception:  # noqa: BLE001 - only a hint
        return []


def login_hint(error: BaseException, profile: str | None) -> str | None:
    """A one-line fix for expired or missing AWS credentials, or None for other errors."""
    import botocore.exceptions as be

    profile = os.environ.get("AWS_PROFILE") or profile or "default"
    if isinstance(error, be.ProfileNotFound):
        known = _available_profiles()
        listed = f" Profiles in ~/.aws/config: {', '.join(known)}." if known else " No profiles are set up: run `aws configure`."
        return f"AWS profile '{profile}' not found.{listed} Pick one with `ns onboard --profile NAME` or $AWS_PROFILE."
    if isinstance(error, be.NoRegionError):
        return "No AWS region is set. Set it with `ns onboard --region` or $AWS_DEFAULT_REGION."
    sso = _profile_is_sso(profile)
    login_cmd = f"aws sso login --profile {profile}" if sso else f"aws configure --profile {profile}"
    login_errors = (be.TokenRetrievalError, be.SSOTokenLoadError, be.UnauthorizedSSOTokenError,
                    be.SSOError, be.NoCredentialsError, be.LoginError)
    text = str(error).lower()
    code = ((getattr(error, "response", None) or {}).get("Error") or {}).get("Code", "")
    if code in ("UnrecognizedClientException", "InvalidClientTokenId", "RequestExpired", "InvalidAccessKeyId",
                "SignatureDoesNotMatch", "InvalidSignatureException", "AuthFailure") or isinstance(
            error, (be.PartialCredentialsError, be.CredentialRetrievalError)):
        action = "Sign in again" if sso else "Check the access key and secret (or refresh the session token)"
        return f"AWS rejected your credentials (profile '{profile}'). {action}: {login_cmd}"
    if isinstance(error, login_errors) or "token has expired" in text or "expiredtoken" in text:
        what = "login has expired or is missing" if sso else "credentials have expired or are missing"
        return f"Your AWS {what} (profile '{profile}'). Run: {login_cmd}"
    if isinstance(error, (be.InvalidRegionError, be.EndpointResolutionError, be.UnknownEndpointError)):
        return (f"AWS region looks wrong ({error}). Set it with `ns onboard --region` or $AWS_DEFAULT_REGION.")
    message = ((getattr(error, "response", None) or {}).get("Error") or {}).get("Message", "").lower()
    if code == "ResourceNotFoundException" and "runtime" in message:
        return ONBOARD_HINT
    if code == "ValidationError" and "stack" in message and "does not exist" in message:
        return ONBOARD_HINT
    if isinstance(error, be.ReadTimeoutError):
        return (f"AWS answered slowly or the runtime is still starting: {error}. "
                "Retry in a minute, then run `ns doctor`.")
    # Base classes of every timeout, refused connection, proxy and DNS failure.
    network_errors = (be.ConnectionError, be.HTTPClientError)
    if isinstance(error, network_errors):
        return NETWORK_HINT.format(error=error)
    return None
