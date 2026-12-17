"""Setting up AWS: the shared base (admin), each developer's runtime, and their keys.

Everything goes through CloudFormation and boto3, so nobody needs Node.js, CDK or
Docker on their laptop.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .aws import make_session
from .config import ENGINES, IDLE_TIMEOUT_RANGE, Config, KrError, atomic_write, config_dir, developer_engines
from .gitlocal import _git
from .output import say

if TYPE_CHECKING:
    import boto3

_TERMINAL_OK = {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
# Stack states from which kr can only tell you what to do; it never guesses.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_STUCK = {"ROLLBACK_FAILED", "DELETE_FAILED", "UPDATE_ROLLBACK_FAILED"}
# Tag that records who created a developer's stack, so two people whose names reduce to the
# same short name (Jane.Doe and jane-doe) can't overwrite each other's runtime and keys.
IDENTITY_TAG = "KrIdentity"
LOG_RETENTION_DAYS = 30
# project.md holds one developer's defaults and project.example.md is a template;
# neither belongs in the shared image, where every steering file is loaded.
_IMAGE_EXCLUDE = {"project.md", "project.example.md", "__pycache__"}
# Only what the Dockerfile COPYs goes into the build zip (an allow-list, so a stray .env, .git or
# node_modules next to it never reaches the registry). Dotfiles are always left out. Keep in step with
# kiro/Dockerfile and kiro/.dockerignore.
_IMAGE_INCLUDE = {"Dockerfile", "healthcheck.py", "warmup.py", "pip-constraints.txt", "run.sh", "kr-remote",
                  "git-credential-tokenvault", "guard", "steering", "claude", "kr-lock", "team-steering"}
# Steering folder of the image, and the folder of the team's files inside the build context.
_TEAM_DIR = "team-steering"
# kr's own lock files sit outside the build context (kiro/), so the zip carries them from <repo>/kr/ as
# kr-lock/<name>, the folder the Dockerfile copies the uv warm-up inputs from.
_LOCK_FILES = ("pyproject.toml", "uv.lock")
# A developer called `base` gets the stack <prefix>-dev-base, which is the shared base stack's name
# when the prefix is `<prefix>-dev`. Reserved so the two can never collide.
RESERVED_NAMES = {"base"}
# Same rule as the Prefix parameter in both templates (a test keeps them in step).
_PREFIX = re.compile(r"[a-z][a-z0-9-]{0,14}")


def validate_prefix(prefix: str) -> str:
    """The prefix, or KrError. Checked before any AWS call so a typo is caught before keys are stored."""
    if not _PREFIX.fullmatch(prefix or ""):
        raise KrError(f"--prefix {prefix!r} isn't valid: use 1 to 15 characters, lower-case letters, digits "
                      "and hyphens, starting with a letter.")
    return prefix


LIFETIME_MARGIN_SECONDS = 1800
DEFAULT_MAX_LIFETIME, DEFAULT_JOB_TIMEOUT = 28800, 27000  # the developer.yaml defaults


def check_lifetime(max_lifetime: int | str | None, job_timeout: int | str | None) -> None:
    """MaxLifetimeSeconds must leave JobTimeoutSeconds + 30 minutes, so kr-remote can end a job and save its
    work before the platform ends the session. CloudFormation Rules can't do arithmetic, so this is checked here."""
    try:
        lifetime = int(max_lifetime) if max_lifetime not in (None, "") else DEFAULT_MAX_LIFETIME
        timeout = int(job_timeout) if job_timeout not in (None, "") else DEFAULT_JOB_TIMEOUT
    except (TypeError, ValueError):
        raise KrError(f"MaxLifetimeSeconds ({max_lifetime!r}) and JobTimeoutSeconds ({job_timeout!r}) "
                      "must be numbers.") from None
    if lifetime < timeout + LIFETIME_MARGIN_SECONDS:
        raise KrError(f"MaxLifetimeSeconds ({lifetime}) must be at least JobTimeoutSeconds ({timeout}) + "
                      f"{LIFETIME_MARGIN_SECONDS}, so a job can be saved before the session ends. Nothing was "
                      "changed. Fix the two parameters on the stack in CloudFormation, then run this again.")


# ------------------------------------------------------------------ names


@dataclass
class Names:
    prefix: str
    developer: str

    @property
    def stack(self) -> str:
        return f"{self.prefix}-dev-{self.developer}"

    @property
    def runtime(self) -> str:
        return f"{self.prefix}_{self.developer}".replace("-", "_")

    @property
    def workload(self) -> str:
        return f"{self.prefix}-{self.developer}"

    @property
    def kiro_provider(self) -> str:
        return f"{self.prefix}-{self.developer}-kiro"

    @property
    def github_provider(self) -> str:
        return f"{self.prefix}-{self.developer}-github"


def base_stack(prefix: str) -> str:
    return f"{prefix}-base"


def image_parameter(prefix: str) -> str:
    return f"/{prefix}/agent-image-uri"


def git_image_tag(source: Path) -> str | None:
    """`git-<12 hex of HEAD>` for the repository holding the image source, `-dirty` when it has
    uncommitted changes. None when the source isn't in a git repository."""
    try:
        sha = _git("rev-parse", "--verify", "HEAD", cwd=source)
        dirty = _git("status", "--porcelain", "--", ".", cwd=source)
    except KrError:
        return None
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        return None
    return f"git-{sha[:12]}" + ("-dirty" if dirty else "")


_BUILD_TAG = re.compile(r":build-(\d+)$")


def build_number(uri: str | None) -> int | None:
    """The N of an image URI ending in :build-N, or None for any other tag (latest, git-...)."""
    match = _BUILD_TAG.search(uri or "")
    return int(match.group(1)) if match else None


def describe_image(session: boto3.Session, uri: str) -> str:
    """The image's tag, plus its git tag when the registry has one: `build-7 (git-1a2b3c4d5e6f)`.
    Falls back to the plain tag when the registry can't be read or the image has no git tag."""
    repo_uri, _, tag = uri.rpartition(":")
    try:
        repo = repo_uri.split("/", 1)[1]
        details = session.client("ecr").describe_images(repositoryName=repo, imageIds=[{"imageTag": tag}])
        tags = details["imageDetails"][0].get("imageTags", [])
    except Exception:  # noqa: BLE001 - display only; fall back to the build tag
        return tag
    git_tags = sorted(t for t in tags if t.startswith("git-"))
    return f"{tag} ({', '.join(git_tags)})" if git_tags else tag


def verify_image_exists(session: boto3.Session, uri: str) -> None:
    """Raise KrError unless the image tag in `uri` exists in its ECR repository. Real errors
    (no permission, wrong Region, network) are reported as such, not read as "tag missing"."""
    from botocore.exceptions import ClientError

    repo_uri, _, tag = uri.rpartition(":")
    try:
        repo = repo_uri.split("/", 1)[1]
        session.client("ecr").describe_images(repositoryName=repo, imageIds=[{"imageTag": tag}])
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code == "ImageNotFoundException":
            raise KrError(f"Image tag '{tag}' doesn't exist in the registry ({repo_uri}). "
                          "Nothing was changed. Check the tag with `ns doctor` or ask your lead.") from None
        if code == "RepositoryNotFoundException":
            raise KrError(f"The image repository '{repo}' doesn't exist. Nothing was changed.") from None
        raise KrError(f"Couldn't check image tag '{tag}' in the registry: {error}. Nothing was changed.") from None
    except IndexError:
        raise KrError(f"'{uri}' isn't an image URI ns can check. Nothing was changed.") from None


def sanitize_name(raw: str) -> str:
    if not re.search(r"[a-z0-9]", raw.lower()):
        raise KrError(f"Can't make a short name from {raw!r}: it needs at least one letter or digit "
                      "(a-z, 0-9). Pass --name.")
    name = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    if len(name) < 2 or not name[0].isalpha():  # the template needs a letter first and 2 to 31 characters
        name = "dev-" + name
    name = name[:30].rstrip("-")
    if name in RESERVED_NAMES:
        raise KrError(f"'{name}' is reserved (the shared stack is called <prefix>-base). Pass a different --name.")
    return name


# Regions the base template has Availability Zone IDs for (AgentCoreAZs in templates/base.yaml; a test keeps them in step).
SUPPORTED_REGIONS = ("us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ca-central-1")
# Session names that change with every login: botocore's default, EC2 instance ids.
_UNSTABLE_SESSION = re.compile(r"botocore-session-.*|i-[0-9a-f]{8,}", re.IGNORECASE)


def check_region(region: str | None) -> None:
    """Fail before any prompt or AWS write when the Region isn't one the base template supports."""
    listed = ", ".join(SUPPORTED_REGIONS)
    if not region:
        raise KrError(f"No AWS Region set. Pass --region. Supported Regions: {listed}.")
    if region not in SUPPORTED_REGIONS:
        raise KrError(f"Region {region} isn't supported. Supported Regions: {listed}. Pass --region with one of them.")


def identity_name(session: boto3.Session) -> str:
    """Who is running kr: the SSO/assumed-role session name, or the IAM user name."""
    return session.client("sts").get_caller_identity()["Arn"].rsplit("/", 1)[-1]


def default_developer_name(session: boto3.Session) -> str:
    """From the AWS identity (e.g. jane.doe -> jane-doe). Names that change between logins need --name."""
    arn = session.client("sts").get_caller_identity()["Arn"]
    raw = arn.rsplit("/", 1)[-1]
    if arn.endswith(":root") or _UNSTABLE_SESSION.fullmatch(raw):
        what = "the AWS root user" if arn.endswith(":root") else f"the session name '{raw}', which changes on every login"
        raise KrError(f"Can't pick a stable developer name from {what}. Pass --name (for example --name jane) "
                      "and use the same name every time.")
    return sanitize_name(raw.split("@")[0])


def _template(name: str) -> str:
    return resources.files("nightshift").joinpath("templates", name).read_text(encoding="utf-8")


# ------------------------------------------------------------------ CloudFormation


def stack_outputs(session: boto3.Session, stack: str) -> dict[str, str]:
    cf = session.client("cloudformation")
    try:
        found = cf.describe_stacks(StackName=stack)["Stacks"][0]
    except cf.exceptions.ClientError as error:
        if "does not exist" in str(error):
            raise KrError(f"Stack {stack} doesn't exist in {session.region_name}.") from None
        raise
    if found["StackStatus"] not in _TERMINAL_OK and not found["StackStatus"].endswith("UPDATE_ROLLBACK_COMPLETE"):
        raise KrError(f"Stack {stack} is {found['StackStatus']}.")
    return {o["OutputKey"]: o["OutputValue"] for o in found.get("Outputs", [])}


def _stack_status(cf, stack: str) -> str | None:
    try:
        return cf.describe_stacks(StackName=stack)["Stacks"][0]["StackStatus"]
    except cf.exceptions.ClientError as error:
        if "does not exist" in str(error):
            return None
        raise


def _check_stack_usable(stack: str, status: str | None) -> None:
    if status and status.endswith("_IN_PROGRESS"):
        raise KrError(f"Stack {stack} is {status}: another change is still running. Wait for it, then run this again.")
    if status in _STUCK:
        raise KrError(f"Stack {stack} is {status}, which needs a person. In the CloudFormation console, "
                      "continue the rollback or delete the stack, then run this again.")


class DeployResult(dict):
    """The stack outputs, plus `changed`: False when CloudFormation had nothing to update."""

    changed: bool = True


def _result(outputs: dict[str, str], changed: bool) -> DeployResult:
    result = DeployResult(outputs)
    result.changed = changed
    return result


def deploy_stack(session: boto3.Session, stack: str, template: str, parameters: dict[str, str | None],
                 tags: dict[str, str], after_delete: Callable[[], None] | None = None,
                 wait: bool = True) -> DeployResult:
    """Create or update a stack, print progress, and return its outputs.

    With wait=False the change is only started and {} is returned (the outputs aren't final yet).
    The result's `changed` is False when the stack was already up to date and nothing was started.

    A parameter value of None keeps the stack's current value. If the stack has no such
    parameter yet (a newer template added it), the template's default applies.
    after_delete runs after a failed first deploy has been cleaned up, before it is retried.
    """
    cf = session.client("cloudformation")
    status = _stack_status(cf, stack)
    _check_stack_usable(stack, status)
    if status in ("ROLLBACK_COMPLETE", "CREATE_FAILED"):
        if "DeveloperName" in parameters and parameters["DeveloperName"] is None:
            # upgrade/keys only send what they change; a recreate has no previous values, and DeveloperName
            # has no template default. Deleting first would leave nothing and then fail on create.
            raise KrError(f"Stack {stack} is left over from a failed first deploy. Nothing was changed. "
                          "Run `ns onboard` (it removes the stack and deploys it again).")
        say(f"Removing {stack}, left over from a failed first deploy...")
        cf.delete_stack(StackName=stack)
        cf.get_waiter("stack_delete_complete").wait(StackName=stack)
        if after_delete:
            after_delete()
        status = None
    known = {p["ParameterKey"] for p in cf.describe_stacks(StackName=stack)["Stacks"][0].get("Parameters", [])} \
        if status else set()
    params = []
    for key, value in parameters.items():
        if value is not None:
            params.append({"ParameterKey": key, "ParameterValue": value})
        elif key in known:
            params.append({"ParameterKey": key, "UsePreviousValue": True})
    args = {"StackName": stack, "TemplateBody": template, "Parameters": params,
            "Capabilities": ["CAPABILITY_IAM"], "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}
    started = time.time()
    if status is None:
        say(f"Creating stack {stack}...")
        cf.create_stack(**args, OnFailure="ROLLBACK")
    else:
        say(f"Updating stack {stack}...")
        try:
            cf.update_stack(**args)
        except cf.exceptions.ClientError as error:
            if "No updates are to be performed" in str(error):
                say("  Already up to date.")
                return _result(stack_outputs(session, stack), False)
            raise
    if not wait:
        return _result({}, True)
    try:
        _wait(cf, stack, started)
    except KeyboardInterrupt:
        say(f"\nStopped waiting. The change to {stack} keeps running in CloudFormation. "
            f"Check it with `{stack_progress_command(stack, session.region_name)}`, or run `ns doctor`.")
        raise
    return _result(stack_outputs(session, stack), True)


def stack_progress_command(stack: str, region: str | None) -> str:
    where = f" --region {region}" if region else ""
    return (f"aws cloudformation describe-stacks --stack-name {stack}{where} "
            "--query Stacks[0].StackStatus --output text")


def _remove_empty_bucket(session: boto3.Session, bucket: str) -> None:
    """After a failed first deploy-base the retained bucket would block the retry. Remove it,
    but only if it holds nothing (no objects, versions or delete markers)."""
    s3 = session.client("s3")
    try:
        found = s3.list_object_versions(Bucket=bucket, MaxKeys=1)
    except s3.exceptions.ClientError as error:
        if error.response.get("Error", {}).get("Code") == "NoSuchBucket":
            return
        raise KrError(f"Couldn't check the leftover bucket {bucket} ({error}). If a failed deploy left it behind, "
                      "the retry will fail with 'already exists'. Fix the access or delete the empty bucket, "
                      "then run this again.") from error
    if found.get("Versions") or found.get("DeleteMarkers"):
        raise KrError(f"Bucket {bucket} is left over from a failed deploy but contains data, so ns won't "
                      "delete it. Empty or rename it yourself, then run this again.")
    s3.delete_bucket(Bucket=bucket)
    say(f"  Removed the empty leftover bucket {bucket}.")


def runtime_log_group(runtime_arn: str) -> str:
    return f"/aws/bedrock-agentcore/runtimes/{runtime_arn.rsplit('/', 1)[-1]}-DEFAULT"


def ensure_log_retention(session: boto3.Session, runtime_arn: str, days: int = LOG_RETENTION_DAYS) -> bool:
    """AgentCore creates the runtime's log group itself, with no expiry, so CloudFormation can't own
    it. Set the retention here. Returns False if the group doesn't exist yet (no session has run)."""
    logs = session.client("logs")
    group = runtime_log_group(runtime_arn)
    try:
        # The prefix also matches longer names, so the exact group can be on a later page.
        match, token = None, None
        while match is None:
            kwargs = {"logGroupNamePrefix": group, **({"nextToken": token} if token else {})}
            page = logs.describe_log_groups(**kwargs)
            match = next((g for g in page["logGroups"] if g["logGroupName"] == group), None)
            token = page.get("nextToken")
            if match is None and not token:
                return False
        if match.get("retentionInDays") != days:
            logs.put_retention_policy(logGroupName=group, retentionInDays=days)
        return True
    except logs.exceptions.ClientError as error:
        say(f"  Couldn't set log retention on {group}: {error}")
        return False


WAIT_TIMEOUT_SECONDS = 3600  # the slowest deploys take well under 15 minutes; this only stops a stuck wait


def _retry_call(call: Callable[[], Any], tries: int = 4) -> Any:
    """call(), retrying throttling and network drops (the same policy as _poll_build)."""
    from botocore.exceptions import BotoCoreError, ClientError

    for attempt in range(tries):
        try:
            return call()
        except (ClientError, BotoCoreError):
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


def poll_interval(elapsed: float) -> float:
    """Seconds to sleep after `elapsed` seconds of waiting: fast at first, then 5 s."""
    if elapsed < 30:
        return 2
    return 5


def _wait(cf, stack: str, since: float, timeout: float = WAIT_TIMEOUT_SECONDS) -> None:
    seen: set[str] = set()
    begun = time.monotonic()
    deadline = begun + timeout
    first = True
    while True:
        if not first:
            time.sleep(poll_interval(time.monotonic() - begun))
        first = False
        if time.monotonic() > deadline:
            raise KrError(f"Stopped waiting for stack {stack} after {int(timeout) // 60} minutes. The change keeps "
                          f"running in CloudFormation; check it with "
                          f"`{stack_progress_command(stack, getattr(getattr(cf, 'meta', None), 'region_name', None))}`.")
        events = _retry_call(lambda: cf.describe_stack_events(StackName=stack))["StackEvents"]
        for event in reversed(events):
            if event["Timestamp"].timestamp() < since - 5 or event["EventId"] in seen:
                continue
            seen.add(event["EventId"])
            status = event["ResourceStatus"]
            if status.endswith(("FAILED", "COMPLETE")) or event["LogicalResourceId"] == stack:
                reason = f": {event['ResourceStatusReason']}" if status.endswith("FAILED") and \
                    event.get("ResourceStatusReason") else ""
                say(f"  {event['LogicalResourceId']} {status}{reason}")
        status = _retry_call(lambda: _stack_status(cf, stack))
        if status is None:
            raise KrError(f"Stack {stack} no longer exists. Check the stack events in CloudFormation.")
        if not status.endswith("IN_PROGRESS"):
            if status not in _TERMINAL_OK:
                raise KrError(f"Stack {stack} ended in {status}. The failed resources are listed above.")
            say(f"  Done in {int(time.time() - since) // 60} min {int(time.time() - since) % 60} s.")
            return


# ------------------------------------------------------------------ admin


def _admin_session(profile: str | None, region: str | None):
    """Session for admin commands: --profile, else the saved profile like other commands.

    Admin commands also work before `ns onboard`, so a missing or unreadable config is not an error.
    """
    try:
        cfg = Config.load()
    except KrError:
        return make_session(profile, region)
    return make_session(profile or cfg.profile, region or cfg.region)


def admin_deploy_base(profile: str | None, region: str | None, prefix: str) -> int:
    validate_prefix(prefix)
    session = _admin_session(profile, region)
    check_region(session.region_name)
    say(f"Deploying the shared base ({base_stack(prefix)}) in {session.region_name}. This creates a VPC with a NAT "
        "gateway (a fixed monthly cost; see Amazon VPC pricing), an S3 bucket, shared storage, an image registry and a CodeBuild project.")
    account = session.client("sts").get_caller_identity()["Account"]
    outputs = deploy_stack(session, base_stack(prefix), _template("base.yaml"),
                           {"Prefix": prefix, "VpcCidr": None, "LogRetentionDays": None}, {"Project": prefix},
                           after_delete=lambda: _remove_empty_bucket(
                               session, f"{prefix}-agents-{account}-{session.region_name}"))
    say(f"\nBase ready. Bucket: {outputs['BucketName']}")
    activate_cost_tags(session)
    say("Next: build the agent image with `ns admin build-image` (from a clone of the Kiro-AgentCore repo).")
    return 0


COST_TAGS = ("Owner", "Project")


def activate_cost_tags(session: boto3.Session) -> bool:
    """Activate the Owner and Project cost allocation tags (budgets filter on them; an inactive tag reads as 0
    spend). Needs ce:UpdateCostAllocationTagsStatus in the management account. True when done; otherwise
    the console step is printed."""
    from botocore.exceptions import BotoCoreError, ClientError

    console = ("Activate them in the Billing console: Cost allocation tags > select Owner and Project > Activate "
               "(a tag shows up there up to 24 hours after the first stack uses it). Until then the per-developer "
               "budget reads 0.")
    try:
        # The Cost Explorer API is only served from us-east-1.
        ce = session.client("ce", region_name="us-east-1")
        response = ce.update_cost_allocation_tags_status(
            CostAllocationTagsStatus=[{"TagKey": key, "Status": "Active"} for key in COST_TAGS])
    except (ClientError, BotoCoreError) as error:
        code = error.response.get("Error", {}).get("Code", "") if isinstance(error, ClientError) else ""
        why = "your role isn't allowed to" if "AccessDenied" in code else f"it failed ({error})"
        say(f"Couldn't activate the cost allocation tags {' and '.join(COST_TAGS)}: {why}. {console}")
        return False
    if response.get("Errors"):
        say(f"The cost allocation tags {' and '.join(COST_TAGS)} aren't active yet (AWS lists them once a "
            f"resource carries them). {console}")
        return False
    say(f"Activated the cost allocation tags {' and '.join(COST_TAGS)}.")
    return True


def _find_image_source(source: str | None) -> Path:
    if source:
        path = Path(source)
        if not (path / "Dockerfile").exists():
            raise KrError(f"No Dockerfile in {path}.")
        return path
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / "kiro" / "Dockerfile").exists():
            return folder / "kiro"
    raise KrError("Couldn't find the image source (kiro/Dockerfile). Run this from a clone of the Kiro-AgentCore "
                  "repo, or pass --source.")


def resolve_team_steering(flag: str | None) -> Path | None:
    """The team steering folder: --team-steering, else $KR_TEAM_STEERING, else the value saved in
    config.json. None means no team steering (the image then holds only kr's own files)."""
    value = (flag or "").strip() or os.environ.get("KR_TEAM_STEERING", "").strip()
    if not value:
        try:
            data = json.loads((config_dir() / "config.json").read_text(encoding="utf-8-sig"))
            saved = data.get("team_steering") if isinstance(data, dict) else None
        except (OSError, ValueError, RecursionError):
            saved = None
        value = saved.strip() if isinstance(saved, str) else ""
    if not value:
        return None
    folder = Path(value).expanduser()
    if not folder.is_dir():
        raise KrError(f"The team steering folder {folder} does not exist. Fix --team-steering, "
                      "$KR_TEAM_STEERING or team_steering in config.json.")
    return folder.resolve()


def _save_team_steering(folder: Path) -> None:
    """Remember the folder in config.json (other keys stay), so the next build needs no option."""
    path = config_dir() / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and data.get("team_steering") != str(folder):
            data["team_steering"] = str(folder)
            atomic_write(path, json.dumps(data, indent=2) + "\n")
    except (OSError, ValueError, RecursionError):
        pass  # kr isn't set up here, or the file is unreadable: the option still works for this build


def ignored_steering(source: Path) -> list[str]:
    """Markdown files in kiro/steering/ that git ignores (old copies of a team's files, say). The build
    leaves them out: a team's own files come in through --team-steering."""
    folder = source / "steering"
    if not folder.is_dir() or shutil.which("git") is None:
        return []
    names = sorted(p.name for p in folder.glob("*.md") if p.name not in _IMAGE_EXCLUDE)
    return [name for name in names
            if subprocess.run(["git", "check-ignore", "-q", "--", f"steering/{name}"], cwd=source,
                              capture_output=True, check=False).returncode == 0]


def _team_files(team: Path, source: Path) -> list[tuple[Path, str]]:
    # Git-ignored leftovers (old copies of these very team files) are not kr's own and stay out of the image.
    own = ({p.name for p in (source / "steering").glob("*.md")} - set(ignored_steering(source))) | {"project.md"}
    files = []
    for path in sorted(team.glob("*.md")):
        if path.is_file() and not path.is_symlink() and not path.name.startswith("."):
            if path.name in own:
                raise KrError(f"{path} has the name of one of kr's own steering files ({path.name}). Rename it.")
            files.append((path, f"{_TEAM_DIR}/{path.name}"))
    return files


def _image_files(source: Path, team: Path | None = None) -> list[tuple[Path, str]]:
    """(path, name in the zip) for each file that goes into the image build, in a stable order.
    The files of the team steering folder, when there is one, go in as team-steering/<name>."""
    files = []
    skipped = {f"steering/{name}" for name in ignored_steering(source)}
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if path.is_dir() or path.is_symlink() or rel.parts[0] not in _IMAGE_INCLUDE or path.suffix == ".pyc":
            continue
        if rel.parts[0] == _TEAM_DIR:
            continue  # only the folder named by the option, never a leftover in the source tree
        if rel.as_posix() in skipped:
            continue
        if any(part in _IMAGE_EXCLUDE or part.startswith(".") for part in rel.parts):
            continue
        files.append((path, rel.as_posix()))
    # The lock files of the commit being built win over any stale kiro/kr-lock/ copy.
    repo_kr = source.resolve().parent / "kr"
    fresh = {name: repo_kr / name for name in _LOCK_FILES if (repo_kr / name).is_file()}
    if fresh:
        files = [(p, n) for p, n in files if not n.startswith("kr-lock/")]
        files += [(path, f"kr-lock/{name}") for name, path in sorted(fresh.items())]
    if team is not None:
        files += _team_files(team, source)
    files.sort(key=lambda item: item[1])
    return files


def _image_bytes(path: Path) -> bytes:
    """File content for the image build with LF line endings. A clone with core.autocrlf=true on Windows has
    CRLF in run.sh and kr-remote, and the Linux image would fail on '#!/bin/bash\\r'."""
    data = path.read_bytes()
    return data if b"\0" in data[:8192] else data.replace(b"\r\n", b"\n")


def _zip_image_source(source: Path, target: Path, team: Path | None = None) -> int:
    files = _image_files(source, team)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.writestr(zipfile.ZipInfo.from_file(path, name), _image_bytes(path), zipfile.ZIP_DEFLATED)
    return len(files)


def steering_hashes(source: Path, team: Path | None = None) -> dict[str, str]:
    """SHA-256 of each steering file that goes into the image. The team's files come from outside the
    repository, so the commit SHA alone doesn't say what the image contains. Names of kr's own files
    are plain; a team file is listed as team-steering/<name>."""
    return {name.removeprefix("steering/"): hashlib.sha256(_image_bytes(path)).hexdigest()
            for path, name in _image_files(source, team)
            if name.startswith(("steering/", f"{_TEAM_DIR}/"))}


def steering_digest(hashes: dict[str, str]) -> str:
    """A short hash over all steering file names and contents: 8 hex characters."""
    whole = hashlib.sha256()
    for name, digest in sorted(hashes.items()):
        whole.update(f"{name}\0{digest}\n".encode())
    return whole.hexdigest()[:8]


def _poll_build(codebuild, build_id: str, tries: int = 4) -> dict:
    """The build's current state, retrying throttling and network drops."""
    from botocore.exceptions import BotoCoreError, ClientError

    for attempt in range(tries):
        try:
            return codebuild.batch_get_builds(ids=[build_id])["builds"][0]
        except (ClientError, BotoCoreError):
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


def _phase_lines(build: dict) -> list[str]:
    """One line per finished CodeBuild phase with its seconds (the measurement every build leaves)."""
    out = []
    for item in build.get("phases") or []:
        seconds = item.get("durationInSeconds")
        if isinstance(seconds, (int, float)) and item.get("phaseType") != "COMPLETED":
            out.append(f"  {item.get('phaseType', '?')}: {int(seconds)} s")
    return out


def admin_build_image(profile: str | None, region: str | None, prefix: str, source: str | None,
                      allow_dirty: bool = False, team_steering: str | None = None) -> int:
    from botocore.exceptions import BotoCoreError, ClientError

    validate_prefix(prefix)
    src = _find_image_source(source)
    team = resolve_team_steering(team_steering)
    if team is not None and team_steering:
        _save_team_steering(team)
    stray = ignored_steering(src)
    if stray and team is None:
        say(f"Note: {src / 'steering'} has {', '.join(stray)}, which the build no longer picks up. "
            "To put such files in the image, pass --team-steering <folder>.")
    git_tag = git_image_tag(src)
    if git_tag and git_tag.endswith("-dirty") and not allow_dirty:
        # A build-N image moves `latest` for every developer, so it must come from committed code.
        raise KrError("The image source has uncommitted changes, so this build would publish code that is "
                      "in no commit and move the latest image for every developer. Commit or stash first, "
                      "or pass allow_dirty (ns admin build-image --allow-dirty). Nothing was built.")
    session = _admin_session(profile, region)
    outputs = stack_outputs(session, base_stack(prefix))
    hashes = steering_hashes(src, team)
    say(f"Packaging {src} ({len(hashes)} steering files" + (f", team files from {team}" if team else "") + "):")
    for name, digest in hashes.items():
        say(f"  {digest[:12]}  " + (name if name.startswith(f"{_TEAM_DIR}/") else f"steering/{name}"))
    # A zip and an S3 key of its own per build: two builds started together can't swap sources.
    token = uuid.uuid4().hex
    key = f"build/{token}.zip"
    tmp = Path(config_dir()) / f"agent-image-{token}.zip"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        files = _zip_image_source(src, tmp, team)
        session.client("s3").upload_file(str(tmp), outputs["BucketName"], key)
    finally:
        tmp.unlink(missing_ok=True)
    say(f"Uploaded {files} files. Building on CodeBuild (arm64); the seconds per phase are printed at the end...")

    if git_tag is None:
        say("Note: the image source isn't in a git repository, so the image gets no git tag.")
    else:
        dirty = git_tag.endswith("-dirty")
        git_tag = f"{git_tag.removesuffix('-dirty')}-s{steering_digest(hashes)}" + ("-dirty" if dirty else "")
        if dirty:
            say("Note: the image source has uncommitted changes; the image is tagged " + git_tag + ".")
    codebuild = session.client("codebuild")
    start = {"projectName": outputs["ImageBuildProject"], "sourceLocationOverride": f"{outputs['BucketName']}/{key}"}
    if git_tag:
        start["environmentVariablesOverride"] = [{"name": "GIT_IMAGE_TAG", "value": git_tag, "type": "PLAINTEXT"}]
    build_id = codebuild.start_build(**start)["build"]["id"]
    phase = ""
    begun = time.monotonic()
    try:
        while True:
            build = _poll_build(codebuild, build_id)
            if build["currentPhase"] != phase:
                phase = build["currentPhase"]
                say(f"  {phase}")
            if build["buildStatus"] != "IN_PROGRESS":
                break
            time.sleep(poll_interval(time.monotonic() - begun))
    except (KeyboardInterrupt, ClientError, BotoCoreError):
        say(f"\nStopped waiting. Build {build_id} keeps running on CodeBuild, and when it succeeds it "
            f"publishes the image itself. Follow it with `aws codebuild batch-get-builds --ids {build_id}`.")
        raise
    if build["buildStatus"] != "SUCCEEDED":
        logs = build.get("logs", {})
        events = []
        try:
            if logs.get("streamName"):
                events = session.client("logs").get_log_events(
                    logGroupName=logs["groupName"], logStreamName=logs["streamName"], limit=30)["events"]
        except (ClientError, BotoCoreError):
            if logs.get("deepLink"):
                say(f"  Couldn't read the build log. See {logs['deepLink']}")
        for event in events:
            say("  | " + event["message"].rstrip())
        raise KrError(f"Image build {build['buildStatus']}. The last log lines are above.")

    for line in _phase_lines(build):
        say(line)
    uri = f"{outputs['ImageRepositoryUri']}:build-{build['buildNumber']}"
    _record_published_image(session, prefix, uri)
    say(f"\nPublished {uri}.")
    if git_tag:
        say(f"Git tag: {outputs['ImageRepositoryUri']}:{git_tag}  (roll back by pinning a runtime to this tag; "
            "a clean git tag that already existed keeps its first image)")
    say("Developers pick it up with `ns upgrade` (new developers get it automatically with `ns onboard`).")
    return 0


def _record_published_image(session: boto3.Session, prefix: str, uri: str) -> None:
    """The CodeBuild project writes the parameter itself after its last push. This is the fallback for a
    project from an older base stack. It never moves the parameter to an older build than the one it holds."""
    from botocore.exceptions import BotoCoreError, ClientError

    ssm = session.client("ssm")
    name = image_parameter(prefix)
    try:
        try:
            current = ssm.get_parameter(Name=name)["Parameter"]["Value"]
        except ssm.exceptions.ParameterNotFound:
            current = None
        have, ours = build_number(current), build_number(uri)
        if current == uri or (have is not None and ours is not None and have > ours):
            return
        ssm.put_parameter(Name=name, Value=uri, Type="String", Overwrite=True,
                          Description="Latest kr agent image (ns admin build-image)")
    except (ClientError, BotoCoreError) as error:  # the build itself succeeded; the project writes this too
        say(f"  Couldn't update {name} ({error}). The build succeeded; the CodeBuild project normally writes it.")


# ------------------------------------------------------------------ keys


TOKEN_PAGE = "https://github.com/settings/personal-access-tokens/new"
TOKEN_TRIES = 3


def check_github_token(token: str, retry: str = "ns keys") -> tuple[str, str | None]:
    """(login, expiry) for a GitHub token, or KrError if GitHub rejects it. retry is the command to run again."""
    request = urllib.request.Request("https://api.github.com/user", headers={
        "Authorization": f"Bearer {token}", "User-Agent": "kr", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # nosec B310 - fixed https URL
            return json.load(response)["login"], response.headers.get("github-authentication-token-expiration")
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise KrError("GitHub rejected that token (HTTP 401): it is wrong, revoked or expired. "
                          f"Create a new one at {TOKEN_PAGE}, then run `{retry}` again.") from None
        raise KrError(f"GitHub answered HTTP {error.code} (rate limit, an organization that requires SSO "
                      "authorization, or an outage). Try again later or authorize the token.") from None
    except (urllib.error.URLError, OSError) as error:  # URLError covers DNS failures; socket.timeout is an OSError
        reason = getattr(error, "reason", error)
        raise KrError(f"Couldn't reach github.com ({reason}). Check your network connection and try again.") from None


def _ask_secret(prompt: str) -> str:
    value = getpass.getpass(f"{prompt}: ").strip()
    if not value:
        raise KrError("Nothing entered.")
    return value


def _check_provider_is_yours(control, session: boto3.Session, names: Names, provider: str, takeover: bool) -> bool:
    """True when the provider exists and may be updated, False when it doesn't exist. Raises KrError
    when it belongs to someone else or its owner can't be read (fails closed)."""
    try:
        existing = control.get_api_key_credential_provider(name=provider)
    except control.exceptions.ResourceNotFoundException:
        return False
    if takeover:
        return True
    try:
        tags = control.list_tags_for_resource(resourceArn=existing["credentialProviderArn"]).get("tags") or {}
    except Exception as error:  # noqa: BLE001 - unknown owner: don't overwrite
        raise KrError(f"Couldn't check who owns the existing key provider {provider} ({error}). "
                      "Nothing was changed.") from None
    owner, identity = tags.get("Owner"), tags.get(IDENTITY_TAG)
    if identity is not None and identity != identity_name(session):
        raise KrError(f"The key provider {provider} belongs to another person ({identity}). "
                      "Pick a different name with --name. Nothing was changed.")
    if identity is None and owner != names.developer:
        raise KrError(f"The key provider {provider} has no owner record for '{names.developer}'. "
                      "Pick a different name with --name. Nothing was changed.")
    return True


def check_key_providers(session: boto3.Session, names: Names, kiro_key: str | None, github_token: str | None,
                        takeover: bool = False) -> None:
    """The ownership check of store_keys, on its own: read-only, so it can run before anything is deployed."""
    control = session.client("bedrock-agentcore-control")
    for provider, value in ((names.kiro_provider, kiro_key), (names.github_provider, github_token)):
        if value is not None:
            _check_provider_is_yours(control, session, names, provider, takeover)


def store_keys(session: boto3.Session, names: Names, kiro_key: str | None, github_token: str | None,
               takeover: bool = False) -> None:
    control = session.client("bedrock-agentcore-control")
    wanted = [(p, v) for p, v in ((names.kiro_provider, kiro_key), (names.github_provider, github_token))
              if v is not None]
    # Ownership of every provider is checked before anything is written.
    exists = {p: _check_provider_is_yours(control, session, names, p, takeover) for p, _ in wanted}
    try:
        control.create_workload_identity(name=names.workload, tags={"Project": names.prefix, "Owner": names.developer})
    except control.exceptions.ConflictException:
        pass  # already exists
    except control.exceptions.ValidationException as error:
        if "already exists" not in str(error).lower():
            raise
    for provider, value in wanted:
        if exists[provider]:
            control.update_api_key_credential_provider(name=provider, apiKey=value)
            if takeover:  # otherwise the old owner's tag makes the next check fail
                arn = control.get_api_key_credential_provider(name=provider)["credentialProviderArn"]
                control.tag_resource(resourceArn=arn, tags={"Owner": names.developer, IDENTITY_TAG: identity_name(session)})
            say(f"  Updated {provider}")
        else:
            control.create_api_key_credential_provider(
                name=provider, apiKey=value,
                tags={"Project": names.prefix, "Owner": names.developer, IDENTITY_TAG: identity_name(session)})
            say(f"  Stored {provider}")


def _ask_secret_optional(prompt: str) -> str | None:
    """Hidden input where an empty answer is allowed (returns None)."""
    return getpass.getpass(f"{prompt}: ").strip() or None


def _prompt_keys(github_user_hint: str | None, kiro: str = "ask",
                 retry: str = "ns keys") -> tuple[str | None, str, str, str | None]:
    """Ask for the keys (hidden input). KR_KIRO_API_KEY / KR_GITHUB_TOKEN skip the prompts (automation).

    kiro says what to do about the Kiro key: "ask" (required), "optional" (Enter keeps the stored key,
    returns None) or "skip" (the developer doesn't use the kiro engine; an env key still counts).
    The GitHub token is always required. A token typed at the prompt that GitHub rejects is asked for again
    (up to TOKEN_TRIES times); one from KR_GITHUB_TOKEN fails at once. retry is the command to name in errors.
    """
    say("Your keys go straight to AgentCore Token Vault; ns never writes them to disk.")
    kiro_key = os.environ.get("KR_KIRO_API_KEY") or None
    if kiro_key is None and kiro == "ask":
        kiro_key = _ask_secret("Kiro API key (from app.kiro.dev)")
    elif kiro_key is None and kiro == "optional":
        kiro_key = _ask_secret_optional("Kiro API key (from app.kiro.dev; Enter keeps the stored one)")
    env_token = os.environ.get("KR_GITHUB_TOKEN")
    if not env_token:
        say(f"GitHub fine-grained token. Create one at {TOKEN_PAGE} with:")
        say("  Resource owner: your own account")
        say("  Repository access: only select repositories (the forks the agent should push to)")
        say("  Permissions: Contents and Pull requests read and write, everything else no access")
        say("  Expiration: your choice (ns shows the date and `ns keys` replaces the token later)")
    for attempt in range(1, TOKEN_TRIES + 1):
        github_token = env_token or _ask_secret("GitHub token")
        try:
            login, expires = check_github_token(github_token, retry)
            break
        except KrError as error:
            if env_token or attempt == TOKEN_TRIES or "rejected that token" not in str(error):
                raise
            say(f"  {error}")
            say(f"  Try again ({attempt} of {TOKEN_TRIES} used).")
    say(f"  GitHub token belongs to {login}" + (f", expires {expires}" if expires else ""))
    if github_user_hint and login.lower() != github_user_hint.lower():
        say(f"  Note: you're configured as GitHub user {github_user_hint}; using {login}.")
    return kiro_key, github_token, login, expires


def _choose_engines(previous: list[str] | None) -> list[str]:
    """Which engines the developer wants: KR_ENGINES (automation), else asked, default claude only.

    A KR_KIRO_API_KEY in the environment means kiro is wanted too. previous is the saved choice of a
    re-onboard (None: none saved)."""
    env = os.environ.get("KR_ENGINES", "").replace(",", " ").lower().split()
    if env:
        bad = [e for e in env if e not in ENGINES]
        if bad:
            raise KrError(f"$KR_ENGINES has {bad[0]!r}; use claude, kiro or both (comma separated).")
        chosen = list(env)
    else:
        default = list(previous) if previous else ["claude"]
        try:
            answer = input(f"Which engines do you want: claude, kiro or both? [{' and '.join(default)}]: ")
        except (EOFError, OSError):  # no terminal: take the default
            answer = ""
        words = answer.replace(",", " ").lower().split()
        words = [w for w in words if w != "and"]
        if not words:
            chosen = default
        elif words == ["both"]:
            chosen = list(ENGINES)
        elif all(w in ENGINES for w in words):
            chosen = words
        else:
            raise KrError(f"Answer claude, kiro or both (you typed {answer.strip()!r}).")
    if os.environ.get("KR_KIRO_API_KEY"):
        chosen.append("kiro")
    return [e for e in ENGINES if e in chosen]


def _saved_config_or_none() -> Config | None:
    try:
        return Config.load()
    except KrError:
        return None


def cmd_keys(profile: str | None, region: str | None) -> int:
    cfg = Config.load()
    session = make_session(profile or cfg.profile, region or cfg.region)
    had = list(developer_engines(cfg))
    engines = list(had)
    if "kiro" not in engines and not os.environ.get("KR_KIRO_API_KEY"):
        try:
            answer = input("Also set up the Kiro engine (needs a Kiro API key)? [y/N]: ")
        except (EOFError, OSError):  # no terminal: take the default
            answer = ""
        if answer.strip().lower() in ("y", "yes"):
            engines.append("kiro")
    if os.environ.get("KR_KIRO_API_KEY") and "kiro" not in engines:
        engines.append("kiro")
    if "kiro" not in engines:
        mode = "skip"
    else:
        mode = "optional" if "kiro" in had else "ask"  # an existing Kiro key can stay
    kiro_key, github_token, login, _ = _prompt_keys(cfg.github_user, kiro=mode)
    store_keys(session, Names(cfg.prefix, cfg.developer), kiro_key, github_token)
    if cfg.engines is not None and "kiro" in engines and "kiro" not in cfg.engines:
        cfg.engines = [e for e in ENGINES if e in engines]
        cfg.save()
    if login.lower() != cfg.github_user.lower():
        say(f"Your GitHub user changed to {login}; updating the runtime...")
        _deploy_developer(session, Names(cfg.prefix, cfg.developer), {"GitHubUsername": login})
        cfg.github_user = login
        cfg.save()
    say("Keys updated. New jobs use them right away; no redeploy needed.")
    return 0


# ------------------------------------------------------------------ onboard / upgrade / offboard


def _git_config(key: str) -> str | None:
    try:
        value = subprocess.run(["git", "config", "--global", key], capture_output=True, encoding="utf-8",
                               errors="replace", check=False).stdout.strip()
    except OSError:
        return None
    return value or None


def cost_guardrail_params(monthly_budget: float | None, budget_email: str | None,
                          current: dict[str, str] | None = None) -> dict[str, str]:
    """Template parameters for the cost guardrails, or {} to keep the stack's values.

    The guardrails are on only when the budget is above 0 and an email is set, so a budget without an
    email (or an email without a budget) is an error instead of a silently disabled guardrail.
    `current` holds the existing stack's values, used when only one of the two is given.
    """
    if monthly_budget is None and budget_email is None:
        return {}
    current = current or {}
    if monthly_budget is not None and not 0 <= monthly_budget <= 1_000_000:  # also rejects NaN
        raise KrError("--monthly-budget must be between 0 and 1000000 (USD). Use 0 to switch the guardrails off.")
    if budget_email is not None and budget_email and not _EMAIL.match(budget_email):
        raise KrError(f"'{budget_email}' doesn't look like an email address (--budget-email).")
    amount = (f"{monthly_budget:.2f}".rstrip("0").rstrip(".")) if monthly_budget is not None else current.get("MonthlyBudgetUsd", "0")
    if monthly_budget is not None and amount == "0" and monthly_budget > 0:
        raise KrError("--monthly-budget must be at least 0.01 USD. Use 0 to switch the guardrails off.")
    email = budget_email if budget_email is not None else current.get("BudgetAlertEmail", "")
    if monthly_budget == 0 and budget_email is None:
        email = ""  # switching off clears the address too
    if float(amount) > 0 and not email:
        raise KrError("--monthly-budget needs an email address for the alerts: add --budget-email you@example.com.")
    if float(amount) == 0 and email:
        raise KrError("--budget-email needs a monthly amount: add --monthly-budget <USD>.")
    params = {"MonthlyBudgetUsd": amount, "BudgetAlertEmail": email}
    was_on = _float_or_zero(current.get("MonthlyBudgetUsd")) > 0
    if float(amount) > 0 and not was_on and current.get("MemoryMiB"):
        # Switching the guardrails on: fit both alarms to this stack's memory. Thresholds left from an
        # older template (for example 32 and 192) never fire for one session below 8192 MiB.
        params.update(alarm_thresholds(current["MemoryMiB"]))
    return params


def _float_or_zero(value: str | None) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


def alarm_thresholds(memory_mib: str | int) -> dict[str, str]:
    """Alarm thresholds in GB-hours for one session of memory_mib, the same ratios as the template defaults
    at 8192 MiB: the hourly alarm at 1.5x one session's hour (12), the daily one at two thirds of a full day
    (128). Rounded up, at least 1."""
    gb = int(memory_mib) / 1024
    return {"ActivityAlarmHourlyGbHours": str(max(1, math.ceil(gb * 1.5))),
            "ActivityAlarmGbHours": str(max(1, math.ceil(gb * 24 * 2 / 3)))}


SUGGESTED_MONTHLY_BUDGET_USD = 100


def _ask_budget(existing: dict[str, str], default_email: str | None) -> dict[str, str]:
    """Ask for MonthlyBudgetUsd and the alert email on a terminal. An existing value above 0 is kept
    and never asked about; with no terminal nothing is asked (ns doctor shows the missing budget)."""
    try:
        if float(existing.get("MonthlyBudgetUsd") or 0) > 0:
            return {}
    except ValueError:
        return {}
    if not sys.stdin.isatty():
        say("No monthly budget alert is set. Pass --monthly-budget and --budget-email, or run `ns upgrade` with them.")
        return {}
    say("Cost guardrails email you when spend passes a monthly budget (they don't stop the runtime).")
    amount = None
    for _ in range(3):
        raw = input(f"Monthly budget in USD [{SUGGESTED_MONTHLY_BUDGET_USD}, 0 = no alerts]: ").strip()
        try:
            amount = float(raw) if raw else float(SUGGESTED_MONTHLY_BUDGET_USD)
        except ValueError:
            say(f"  '{raw}' isn't a number. Type an amount such as 100, or 0 for no alerts.")
            continue
        if not 0 <= amount <= 1_000_000:  # also rejects NaN and inf
            say("  Use an amount between 0 and 1000000.")
            amount = None
            continue
        break
    if amount is None:
        raise KrError("No valid budget entered. Run `ns onboard` again, or pass --monthly-budget and --budget-email.")
    if amount == 0:
        return {}
    shown = f" [{default_email}]" if default_email else ""
    for _ in range(3):
        email = input(f"Email for the alerts{shown}: ").strip() or (default_email or "")
        if _EMAIL.match(email):
            return cost_guardrail_params(amount, email, existing)
        say(f"  '{email}' doesn't look like an email address.")
    raise KrError("No valid email entered. Run `ns onboard` again, or pass --monthly-budget and --budget-email.")


# Every parameter of developer.yaml. CloudFormation resets a parameter that an update leaves out to its default,
# so each one is passed as None (keep the stack's value) unless the caller changes it. A test keeps this list
# in step with the template.
DEVELOPER_PARAMETERS = (
    "Prefix", "DeveloperName", "RuntimeName", "GitHubUsername", "GitUserName", "GitUserEmail", "ImageUri",
    "MemoryMiB", "IdleTimeoutSeconds", "MaxLifetimeSeconds", "AwsAccess", "MonthlyBudgetUsd", "BudgetAlertEmail",
    "BedrockBudgetUsd", "ActivityAlarmGbHours", "ActivityAlarmHourlyGbHours", "BedrockRegion",
    "BedrockProfilePrefix", "JobMaxUsd", "JobTimeoutSeconds")


def bedrock_budget_params(bedrock_budget: float | None, email: str | None) -> dict[str, str]:
    """{"BedrockBudgetUsd": ...} for --bedrock-budget, or {} to keep the stack's value. email is the alert
    address the stack will have; the budget is only created with one."""
    if bedrock_budget is None:
        return {}
    if not 0 <= bedrock_budget <= 1_000_000:  # also rejects NaN
        raise KrError("--bedrock-budget must be between 0 and 1000000 (USD). Use 0 to switch it off.")
    amount = f"{bedrock_budget:.2f}".rstrip("0").rstrip(".")
    if bedrock_budget > 0 and amount == "0":
        raise KrError("--bedrock-budget must be at least 0.01 USD. Use 0 to switch it off.")
    if bedrock_budget > 0 and not email:
        raise KrError("--bedrock-budget needs an email address for the alerts: add --budget-email you@example.com.")
    return {"BedrockBudgetUsd": amount}


def _deploy_developer(session: boto3.Session, names: Names, changes: dict[str, str],
                      wait: bool = True) -> DeployResult:
    params: dict[str, str | None] = {k: None for k in DEVELOPER_PARAMETERS}
    params.update(changes)
    # Stack updates replace all tags, so carry the existing ones (including who owns the stack).
    existing = _stack_tags(session, names.stack)
    tags = {"Project": names.prefix, "Owner": names.developer,
            IDENTITY_TAG: existing.get(IDENTITY_TAG) or identity_name(session)}
    outputs = deploy_stack(session, names.stack, _template("developer.yaml"), params, tags,
                           wait=wait)
    if wait:  # without waiting there are no outputs yet
        ensure_log_retention(session, outputs["RuntimeArn"])
    return outputs


def _stack_parameters(session: boto3.Session, stack: str) -> dict[str, str]:
    stacks = session.client("cloudformation").describe_stacks(StackName=stack)["Stacks"]
    return {p["ParameterKey"]: p.get("ParameterValue", "") for p in stacks[0].get("Parameters", [])}


def _stack_tags(session: boto3.Session, stack: str) -> dict[str, str]:
    cf = session.client("cloudformation")
    if not _stack_status(cf, stack):
        return {}
    return {t["Key"]: t["Value"] for t in cf.describe_stacks(StackName=stack)["Stacks"][0].get("Tags", [])}


def check_runtime_name_is_free(session: boto3.Session, names: Names) -> None:
    """Refuse to create a runtime whose name another stack already uses. Names.runtime maps '-' to '_', so
    prefix kr-a with developer b and prefix kr with developer a-b both give kr_a_b. Names of existing
    stacks can't change, so a new clash is reported instead. Best effort: without list access the
    deploy itself still fails on the duplicate name."""
    from botocore.exceptions import BotoCoreError, ClientError

    if _stack_status(session.client("cloudformation"), names.stack):
        return  # this stack's own runtime
    control = session.client("bedrock-agentcore-control")
    try:
        for page in control.get_paginator("list_agent_runtimes").paginate():
            for runtime in page.get("agentRuntimes", []):
                if runtime.get("agentRuntimeName") == names.runtime:
                    raise KrError(f"The runtime name '{names.runtime}' is already used by another stack (prefix "
                                  f"and name combinations like kr-a + b and kr + a-b map to the same name). "
                                  "Pick a different one with --name. Nothing was changed.")
    except (ClientError, BotoCoreError):
        return


def check_name_is_yours(session: boto3.Session, names: Names, takeover: bool) -> None:
    """Refuse to onboard over somebody else's stack: two identities can reduce to the same short
    name (Jane.Doe and jane-doe), and onboarding would overwrite their runtime and keys."""
    status = _stack_status(session.client("cloudformation"), names.stack)
    # A stack that is mid-change or stuck can't be deployed to: say so before any key is stored.
    _check_stack_usable(names.stack, status)
    if takeover or not status:
        return
    tags = _stack_tags(session, names.stack)
    me, owner = identity_name(session), tags.get(IDENTITY_TAG)
    if owner and owner != me:
        raise KrError(f"The name '{names.developer}' already belongs to another person ({owner}). "
                      "Pick a different one with --name. If that was you under an old login name, "
                      "run again with --takeover.")
    if not owner:
        try:
            mine = Config.load()
        except KrError:
            mine = None
        if not (mine and mine.developer == names.developer and mine.prefix == names.prefix):
            raise KrError(f"A stack for '{names.developer}' exists, but this machine isn't set up for it and "
                          "it has no owner record. Pick a different name with --name, or run again with "
                          "--takeover if it is yours.")


def _caller_arn(profile: str | None, region: str | None) -> str:
    try:
        return make_session(profile, region).client("sts").get_caller_identity()["Arn"]
    except Exception:  # noqa: BLE001 - only used to word an error
        return "the role you signed in with"


def cmd_onboard(profile: str | None, region: str | None, prefix: str, name: str | None, memory: int | None,
                idle_timeout: int | None, smoke_test: bool, takeover: bool = False, aws_access: str | None = "none",
                monthly_budget: float | None = None, budget_email: str | None = None,
                bedrock_budget: float | None = None, yes: bool = False) -> int:
    """memory, idle_timeout and aws_access may be None: an existing stack keeps its value, a new one
    gets the template default. yes skips the question before anything is created."""
    from botocore.exceptions import ClientError

    try:
        return _onboard(profile, region, prefix, name, memory, idle_timeout, smoke_test, takeover, aws_access,
                        monthly_budget, budget_email, bedrock_budget, yes)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code not in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation"):
            raise
        raise KrError(
            f"AWS denied this step ({error.response.get('Error', {}).get('Message') or code}). The role "
            f"{_caller_arn(profile, region)} can't set up a runtime. Ask your AWS admin (the person who ran "
            "`ns admin deploy-base`) to give that role the developer onboarding permissions, then run "
            "`ns onboard` again.") from None


def _onboard(profile: str | None, region: str | None, prefix: str, name: str | None, memory: int | None,
             idle_timeout: int | None, smoke_test: bool, takeover: bool, aws_access: str | None,
             monthly_budget: float | None, budget_email: str | None, bedrock_budget: float | None,
             yes: bool) -> int:
    from botocore.exceptions import ClientError

    low, high = IDLE_TIMEOUT_RANGE
    if idle_timeout is not None and not low <= idle_timeout <= high:
        raise KrError(f"--idle-timeout must be between {low} and {high} seconds.")
    validate_prefix(prefix)
    if monthly_budget and monthly_budget > 0 and budget_email is None:
        budget_email = _git_config("user.email")  # a budget without an address would be refused
        if budget_email:
            say(f"Budget alerts go to {budget_email} (from git config user.email); change it with --budget-email.")
    guardrails = cost_guardrail_params(monthly_budget, budget_email)  # reject bad input before any AWS call
    bedrock_params = bedrock_budget_params(bedrock_budget, budget_email or "-")  # range check; the alert address is checked below
    session = make_session(profile, region)
    check_region(session.region_name)  # before any prompt or key
    identity = session.client("sts").get_caller_identity()
    developer = sanitize_name(name) if name else default_developer_name(session)
    names = Names(prefix, developer)
    say(f"Setting up ns for '{developer}' in account {identity['Account']}, {session.region_name}.")

    try:
        base = stack_outputs(session, base_stack(prefix))
    except KrError as error:
        if "doesn't exist" not in str(error):
            raise
        raise KrError(f"The shared base ({base_stack(prefix)}) isn't deployed in account {identity['Account']}, "
                      f"{session.region_name}. If you are the admin: run `ns admin deploy-base`, then "
                      "`ns admin build-image` (from a clone of the repository). Otherwise ask your lead.") from None
    check_name_is_yours(session, names, takeover)  # before anything is stored or overwritten
    check_runtime_name_is_free(session, names)
    ssm = session.client("ssm")
    try:
        image = ssm.get_parameter(Name=image_parameter(prefix))["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        raise KrError("No agent image has been published yet. Ask your lead to run `ns admin build-image`.") from None

    try:
        existing = _stack_parameters(session, names.stack) if _stack_status(session.client("cloudformation"), names.stack) else {}
    except ClientError:
        existing = {}
    check_lifetime(existing.get("MaxLifetimeSeconds"), existing.get("JobTimeoutSeconds"))
    if not guardrails:  # flags win; an existing budget is kept
        guardrails = _ask_budget(existing, _git_config("user.email"))
    alert_email = guardrails.get("BudgetAlertEmail", existing.get("BudgetAlertEmail", ""))
    if bedrock_params and bedrock_params["BedrockBudgetUsd"] != "0" and not alert_email:
        raise KrError("--bedrock-budget needs an email address for the alerts: add --budget-email you@example.com.")

    before = _saved_config_or_none()
    same = before is not None and before.developer == developer and before.prefix == prefix
    previous = list(developer_engines(before)) if same and before is not None else None
    engines = _choose_engines(previous)
    if "kiro" not in engines:
        kiro_mode = "skip"
    elif previous and "kiro" in previous:
        kiro_mode = "optional"  # a re-run keeps the Kiro key already in the Token Vault
    else:
        kiro_mode = "ask"

    say("\nPlan:")
    say(f"  Account:  {identity['Account']}")
    say(f"  Region:   {session.region_name}")
    say(f"  Name:     {developer} (stack {names.stack}{', exists: settings are kept' if existing else ''})")
    say(f"  Engines:  {' and '.join(engines)}")
    if guardrails.get("MonthlyBudgetUsd", "0") != "0" and guardrails.get("BudgetAlertEmail"):
        say(f"  Budget:   ${guardrails['MonthlyBudgetUsd']} a month, alerts to {guardrails['BudgetAlertEmail']}")
    if bedrock_params.get("BedrockBudgetUsd", "0") != "0":
        say(f"  Bedrock:  ${bedrock_params['BedrockBudgetUsd']} a month for the whole account, alerts to {alert_email}")
    if not yes and sys.stdin.isatty():
        try:
            answer = input("Create this? [Y/n]: ").strip().lower()
        except EOFError:
            answer = "n"
        if answer not in ("", "y", "yes"):
            say("Cancelled. Nothing was changed.")
            return 1

    kiro_key, github_token, login, _ = _prompt_keys(None, kiro=kiro_mode, retry="ns onboard")
    # Deploy first and store the keys last: a failed deploy then leaves nothing half done in the Token Vault.
    # Ownership of the key providers is checked now, before anything is created.
    check_key_providers(session, names, kiro_key, github_token, takeover)

    git_name = _git_config("user.name") or login
    git_email = _git_config("user.email") or f"{login}@users.noreply.github.com"
    say(f"Commits will be made as {git_name} <{git_email}>.")
    say("Deploying your runtime (about 3 to 5 minutes)...")
    # None keeps an existing stack's value (omitting a parameter would reset a re-onboarded stack to the
    # default); a new stack gets the template default.
    params: dict[str, str | None] = {k: None for k in DEVELOPER_PARAMETERS}
    params.update({
        "Prefix": prefix, "DeveloperName": developer, "RuntimeName": names.runtime, "GitHubUsername": login,
        "GitUserName": git_name, "GitUserEmail": git_email, "ImageUri": image,
        "MemoryMiB": None if memory is None else str(memory),
        "IdleTimeoutSeconds": None if idle_timeout is None else str(idle_timeout),
        "AwsAccess": aws_access, **guardrails, **bedrock_params})
    try:
        outputs = deploy_stack(session, names.stack, _template("developer.yaml"), params,
                               {"Project": prefix, "Owner": developer, IDENTITY_TAG: identity_name(session)})
    except (KeyboardInterrupt, KrError):
        say("The runtime isn't ready, no settings were saved and no keys were stored. "
            "Run `ns onboard` again to finish (it asks for the keys again).")
        raise
    if idle_timeout is None:
        idle_timeout = int(existing.get("IdleTimeoutSeconds") or 3600)
    used_profile = os.environ.get("AWS_PROFILE") or profile  # what make_session actually used
    cfg = Config(profile=used_profile, region=session.region_name, prefix=prefix, developer=developer,
                 github_user=login, bucket=base["BucketName"], runtime_arn=outputs["RuntimeArn"], stack=names.stack,
                 idle_timeout=idle_timeout, engines=engines, engine_notice_shown=True)
    if same and before is not None:  # a re-run keeps the saved default engine and its notice state
        cfg.engine = before.engine
        cfg.engine_notice_shown = before.engine_notice_shown or before.engine is not None
    path = cfg.save()
    say(f"Saved settings to {path}.")
    say("Storing keys...")
    try:
        store_keys(session, names, kiro_key, github_token, takeover)
    except (KeyboardInterrupt, KrError):
        say("Your runtime is deployed and your settings are saved, but the keys were not stored. "
            "Run `ns keys` to store them.")
        raise
    del kiro_key, github_token
    ensure_log_retention(session, outputs["RuntimeArn"])
    if smoke_test:
        from .doctor import run_doctor

        say("\nChecking everything works...")
        failed = run_doctor(quick=False)
        ensure_log_retention(session, outputs["RuntimeArn"])  # the group exists once a session has run
        if failed:
            say("\nYour runtime was deployed and your settings are saved, but the health check failed. "
                "Fix what it reported, then run `ns doctor` again.")
            return 1
    say("\nYou're set up. Next:")
    say("  1. cd into a git repository (a clone of a repo your token can push to)")
    say('  2. ns run "Fix the bug..."   give the agent a task; it pushes a branch to your fork')
    say("  3. ns status | ns logs | ns office   watch it; `ns stop` ends the session when you're done")
    if guardrails.get("BudgetAlertEmail") or bedrock_params.get("BedrockBudgetUsd", "0") != "0":
        say(f"\nOne more thing: AWS emails {alert_email} to confirm the alert subscription. Open it and click "
            "Confirm subscription, or the budget alerts will never arrive.")
    return 0


def pinned_image_uri(latest: str, tag: str) -> str:
    """The image URI for `tag` (for example build-7 or git-1a2b3c4d5e6f) in the same repository as `latest`."""
    if tag == "latest":
        raise KrError("'latest' can't be pinned: it moves with every build, and a runtime already on that URI "
                      "is never updated. Use build-<number>, or run `ns upgrade` without --image.")
    if not re.fullmatch(r"(build-\d+|git-[0-9a-f]{12}(-s[0-9a-f]{8})?(-dirty)?)", tag):
        raise KrError(f"'{tag}' isn't an image tag ns builds. Use build-<number> or git-<12 hex characters>.")
    return f"{latest.rpartition(':')[0]}:{tag}"


RUNTIME_READY_POLLS = 30  # 30 polls x 2 s = the 60 s cap
RUNTIME_READY_URI_POLLS = 10  # READY with a differently spelled URI: accept after 10 x 2 s = 20 s


def _image_ref(uri: str) -> tuple[str, str]:
    """(repository path, tag) of an image URI, ignoring the registry host; a digest form has an empty tag."""
    name = uri.split("@", 1)[0]
    first, sep, rest = name.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost"):
        name = rest
    repo, _, tag = name.partition(":")
    return repo, tag


def _wait_runtime_image(session: boto3.Session, runtime_arn: str, image: str,
                        sleep: Callable[[float], None] = time.sleep) -> bool:
    """Wait (up to about 60 s) until the runtime is READY on `image`; the stack can finish first.

    Best effort: a runtime that can't be read is not a failure of the upgrade. Returns True when confirmed."""
    try:
        control = session.client("bedrock-agentcore-control")
        runtime_id = runtime_arn.rsplit("/", 1)[-1]
        first_updated = None
        for attempt in range(RUNTIME_READY_POLLS):
            found = control.get_agent_runtime(agentRuntimeId=runtime_id)
            if attempt == 0:
                first_updated = found.get("lastUpdatedAt")
            status = found["status"]
            uri = found["agentRuntimeArtifact"]["containerConfiguration"]["containerUri"]
            if not isinstance(status, str) or not isinstance(uri, str):
                return False
            if status == "READY":
                if uri == image or _image_ref(uri) == _image_ref(image):
                    return True
                # Another spelling of the URI (a digest): READY and changed since the first poll is enough.
                updated = found.get("lastUpdatedAt")
                if attempt >= RUNTIME_READY_URI_POLLS and updated is not None and updated != first_updated:
                    return True
            if status.endswith("FAILED"):
                break
            if attempt < RUNTIME_READY_POLLS - 1:
                sleep(2)
    except Exception:  # noqa: BLE001 - best effort
        return False
    say("  The stack is updated but the runtime isn't READY on the new image yet. "
        "Run `ns doctor` in a minute before your next job.")
    return False


def cmd_upgrade(profile: str | None, region: str | None, aws_access: str | None = None,
                monthly_budget: float | None = None, budget_email: str | None = None,
                image_tag: str | None = None, wait: bool = True, bedrock_budget: float | None = None) -> int:
    from botocore.exceptions import ClientError

    cfg = Config.load()
    session = make_session(profile or cfg.profile, region or cfg.region)
    names = Names(cfg.prefix, cfg.developer)
    try:
        image = session.client("ssm").get_parameter(Name=image_parameter(cfg.prefix))["Parameter"]["Value"]
    except ClientError as error:
        raise KrError("Can't read the published agent image "
                      f"({error.response.get('Error', {}).get('Code', 'error')}). Ask your lead to run "
                      "`ns admin build-image`, or to give you read access to it.") from None
    if image_tag:  # roll back (or forward) to a specific build instead of the latest
        image = pinned_image_uri(image, image_tag)
        verify_image_exists(session, image)
    else:  # the published image is the target; never silently move to an older build than the running one
        running, target = build_number(_stack_parameters(session, names.stack).get("ImageUri")), build_number(image)
        if running is not None and target is not None and target < running:
            raise KrError(f"Your runtime is on build-{running}, which is newer than the published build-{target}. "
                          f"Nothing was changed. To move to build-{target} anyway, run "
                          f"`ns upgrade --image build-{target}`.")
    current = _stack_parameters(session, names.stack)
    check_lifetime(current.get("MaxLifetimeSeconds"), current.get("JobTimeoutSeconds"))
    say(f"Moving your runtime to {image} [{describe_image(session, image)}]...")
    changes = {"ImageUri": image}
    if aws_access:
        changes["AwsAccess"] = aws_access
    if monthly_budget is not None or budget_email is not None:
        changes.update(cost_guardrail_params(monthly_budget, budget_email, current))
    if bedrock_budget is not None:
        email = changes.get("BudgetAlertEmail", current.get("BudgetAlertEmail", ""))
        changes.update(bedrock_budget_params(bedrock_budget, email))
    if not wait:
        result = _deploy_developer(session, names, changes, wait=False)
        if not getattr(result, "changed", True):
            say(f"Already up to date: stack {names.stack} already uses {image}. No update was started.")
            return 0
        say(f"Update started for stack {names.stack} (target image {image}). It takes about 4-5 minutes.")
        say(f"Check progress with `ns doctor` or `{stack_progress_command(names.stack, session.region_name)}`.")
        say("Log retention is set by the next `ns upgrade` without --no-wait.")
        return 0
    result = _deploy_developer(session, names, changes)
    if not getattr(result, "changed", True):
        say("Nothing to change: your runtime is already up to date.")
        return 0
    _wait_runtime_image(session, cfg.runtime_arn, image)
    say("Done. New sessions use the new image; stop the current one with `ns stop` to switch now.")
    return 0


def _delete_prefix(s3, bucket: str, prefix: str) -> tuple[int, list[str]]:
    """Delete every version under a prefix. Returns (deleted count, error messages)."""
    deleted, errors = 0, []
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=prefix):
        batch = [{"Key": v["Key"], "VersionId": v["VersionId"]}
                 for v in page.get("Versions", []) + page.get("DeleteMarkers", [])]
        for i in range(0, len(batch), 1000):
            response = s3.delete_objects(Bucket=bucket, Delete={"Objects": batch[i:i + 1000], "Quiet": True})
            failed = response.get("Errors") or []
            errors += [f"{e.get('Key')}: {e.get('Code')} {e.get('Message', '')}".strip() for e in failed]
            deleted += len(batch[i:i + 1000]) - len(failed)
    return deleted, errors


def _check_stack_is_yours(session: boto3.Session, names: Names) -> None:
    """Refuse to delete a stack whose KrIdentity tag names someone else. An untagged stack (made before
    the tag existed) is accepted because the local settings are all there is to go on."""
    if not _stack_status(session.client("cloudformation"), names.stack):
        return
    owner = _stack_tags(session, names.stack).get(IDENTITY_TAG)
    if owner and owner != identity_name(session):
        raise KrError(f"Stack {names.stack} belongs to another person ({owner}), not to you. Nothing was "
                      "deleted. If your settings are out of date, fix or remove them; if you were that "
                      "person under an old login name, run `ns onboard --takeover` first.")


def cmd_offboard(profile: str | None, region: str | None, delete_files: bool, yes: bool,
                 force_files: bool = False) -> int:
    cfg = Config.load()
    session = make_session(profile or cfg.profile, region or cfg.region)
    names = Names(cfg.prefix, cfg.developer)
    _check_stack_is_yours(session, names)  # a stale or edited config.json must not reach someone else's stack
    say(f"This deletes {cfg.developer}'s runtime, IAM role and Token Vault keys"
        + (", and all their files on the shared storage." if delete_files else ". Files on the shared storage are kept."))
    if not yes and input(f"Type '{cfg.developer}' to confirm: ").strip() != cfg.developer:
        raise KrError("Not confirmed; nothing was deleted.")

    # Each step runs even if an earlier one failed, and what failed is reported at the end. Nothing
    # local is removed unless everything worked, so the same command can be run again.
    problems: list[str] = []

    def attempt(what: str, action: Callable[[], None]) -> bool:
        try:
            action()
            return True
        except Exception as error:  # noqa: BLE001 - report and carry on with the other steps
            problems.append(f"{what}: {error}")
            say(f"  FAILED {what}: {error}")
            return False

    cf = session.client("cloudformation")
    control = session.client("bedrock-agentcore-control")
    # With the stack gone there is no owner tag to check, so the names in a stale or edited config.json
    # are all that point at the keys. Check each key provider's owner before deleting it.
    stack_was_gone = not _stack_status(cf, names.stack)
    identities_are_mine = True

    def delete_stack() -> None:
        if _stack_status(cf, names.stack):
            say(f"Deleting stack {names.stack}...")
            cf.delete_stack(StackName=names.stack)
            cf.get_waiter("stack_delete_complete").wait(StackName=names.stack,
                                                        WaiterConfig={"Delay": 10, "MaxAttempts": 90})

    def delete_identity(name: str, kind: str) -> None:
        if stack_was_gone and kind == "provider":
            nonlocal identities_are_mine
            try:
                if not _check_provider_is_yours(control, session, names, name, False):
                    return  # already gone
            except KrError:
                identities_are_mine = False
                raise
        elif stack_was_gone and not identities_are_mine:
            raise KrError(f"Kept {name}: the key providers for '{names.developer}' belong to someone else.")
        try:
            if kind == "provider":
                control.delete_api_key_credential_provider(name=name)
            else:
                control.delete_workload_identity(name=name)
            say(f"  Deleted {name}")
        except control.exceptions.ResourceNotFoundException:
            pass

    def delete_log_group() -> None:
        # AgentCore created this group itself, so deleting the stack doesn't remove it.
        logs = session.client("logs")
        group = runtime_log_group(cfg.runtime_arn)
        try:
            logs.delete_log_group(logGroupName=group)
            say(f"  Deleted log group {group}")
        except logs.exceptions.ResourceNotFoundException:
            pass
        except logs.exceptions.ClientError as error:
            if error.response.get("Error", {}).get("Code") not in ("AccessDenied", "AccessDeniedException"):
                raise
            say(f"  Couldn't delete log group {group} ({error}). Delete it yourself if you want it gone: "
                f"aws logs delete-log-group --log-group-name {group}")

    stack_deleted = attempt(f"stack {names.stack}", delete_stack)
    attempt("runtime log group", delete_log_group)
    for provider in (names.kiro_provider, names.github_provider):
        attempt(provider, lambda provider=provider: delete_identity(provider, "provider"))
    attempt(names.workload, lambda: delete_identity(names.workload, "identity"))
    # AgentCore also creates a workload identity for the runtime itself, named after its ID.
    attempt("runtime workload identity",
            lambda: delete_identity(cfg.runtime_arn.rsplit("/", 1)[-1], "identity"))
    if delete_files and not stack_deleted and not force_files:
        # The runtime may still be running and writing to this storage; the files are the only copy.
        say(f"  Kept the files under agents/users/{cfg.developer}/ and exchange/{cfg.developer}/ because "
            f"stack {names.stack} was not deleted. Run `ns offboard --delete-files` again once it is gone.")
    elif delete_files:
        s3 = session.client("s3")
        for prefix in (f"agents/users/{cfg.developer}/", f"exchange/{cfg.developer}/"):
            def purge(prefix: str = prefix) -> None:
                count, errors = _delete_prefix(s3, cfg.bucket, prefix)
                say(f"  Deleted {count} stored object versions under {prefix}")
                if errors:
                    raise KrError(f"{len(errors)} objects could not be deleted (first: {errors[0]})")
            attempt(f"files under {prefix}", purge)
    if problems:
        say(f"\nOffboarding is incomplete ({len(problems)} problem(s)). Fix the cause and run `ns offboard` again; "
            "your local settings were kept for that.")
        return 1
    for file in ("config.json", "state.json"):
        (config_dir() / file).unlink(missing_ok=True)
    say("Offboarded.")
    return 0