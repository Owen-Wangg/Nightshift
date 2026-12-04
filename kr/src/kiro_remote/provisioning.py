"""Setting up AWS: the shared base (admin), each developer's runtime, and their keys.

Everything goes through CloudFormation and boto3, so nobody needs Node.js, CDK or
Docker on their laptop.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import boto3

from .aws import make_session
from .config import Config, KrError, config_dir, progress_stream
from .gitlocal import _git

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
_IMAGE_INCLUDE = {"Dockerfile", "healthcheck.py", "run.sh", "kr-remote", "git-credential-tokenvault",
                  "guard", "steering"}
# A developer called `base` gets the stack <prefix>-dev-base, which is the shared base stack's name
# when the prefix is `<prefix>-dev`. Reserved so the two can never collide.
RESERVED_NAMES = {"base"}


def say(message: str = "") -> None:
    print(message, file=progress_stream(), flush=True)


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


def identity_name(session: boto3.Session) -> str:
    """Who is running kr: the SSO/assumed-role session name, or the IAM user name."""
    return session.client("sts").get_caller_identity()["Arn"].rsplit("/", 1)[-1]


def default_developer_name(session: boto3.Session) -> str:
    """From the AWS identity (e.g. jane.doe -> jane-doe)."""
    return sanitize_name(identity_name(session).split("@")[0])


def _template(name: str) -> str:
    return resources.files("kiro_remote").joinpath("templates", name).read_text()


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
            f"Check it with `{stack_progress_command(stack, session.region_name)}`, or run `kr doctor`.")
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
    except s3.exceptions.ClientError:
        return  # doesn't exist, or isn't ours to look at
    if found.get("Versions") or found.get("DeleteMarkers"):
        raise KrError(f"Bucket {bucket} is left over from a failed deploy but contains data, so kr won't "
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
        found = logs.describe_log_groups(logGroupNamePrefix=group)["logGroups"]
        if not any(g["logGroupName"] == group for g in found):
            return False
        if next(g for g in found if g["logGroupName"] == group).get("retentionInDays") != days:
            logs.put_retention_policy(logGroupName=group, retentionInDays=days)
        return True
    except logs.exceptions.ClientError as error:
        say(f"  Couldn't set log retention on {group}: {error}")
        return False


def _wait(cf, stack: str, since: float) -> None:
    seen: set[str] = set()
    while True:
        time.sleep(10)
        events = cf.describe_stack_events(StackName=stack)["StackEvents"]
        for event in reversed(events):
            if event["Timestamp"].timestamp() < since - 5 or event["EventId"] in seen:
                continue
            seen.add(event["EventId"])
            status = event["ResourceStatus"]
            if status.endswith(("FAILED", "COMPLETE")) or event["LogicalResourceId"] == stack:
                reason = f": {event['ResourceStatusReason']}" if status.endswith("FAILED") and \
                    event.get("ResourceStatusReason") else ""
                say(f"  {event['LogicalResourceId']} {status}{reason}")
        status = _stack_status(cf, stack)
        if status and not status.endswith("IN_PROGRESS"):
            if status not in _TERMINAL_OK:
                raise KrError(f"Stack {stack} ended in {status}. The failed resources are listed above.")
            say(f"  Done in {int(time.time() - since) // 60} min {int(time.time() - since) % 60} s.")
            return


# ------------------------------------------------------------------ admin


def _admin_session(profile: str | None, region: str | None):
    """Session for admin commands: --profile, else the saved profile like other commands.

    Admin commands also work before `kr onboard`, so a missing or unreadable config is not an error.
    """
    try:
        cfg = Config.load()
    except KrError:
        return make_session(profile, region)
    return make_session(profile or cfg.profile, region or cfg.region)


def admin_deploy_base(profile: str | None, region: str | None, prefix: str) -> int:
    session = _admin_session(profile, region)
    say(f"Deploying the shared base ({base_stack(prefix)}) in {session.region_name}. This creates a VPC with a NAT "
        "gateway (a fixed monthly cost; see Amazon VPC pricing), an S3 bucket, shared storage, an image registry and a CodeBuild project.")
    account = session.client("sts").get_caller_identity()["Account"]
    outputs = deploy_stack(session, base_stack(prefix), _template("base.yaml"),
                           {"Prefix": prefix, "VpcCidr": None, "LogRetentionDays": None}, {"Project": prefix},
                           after_delete=lambda: _remove_empty_bucket(
                               session, f"{prefix}-agents-{account}-{session.region_name}"))
    say(f"\nBase ready. Bucket: {outputs['BucketName']}")
    say("Next: build the agent image with `kr admin build-image` (from a clone of the Kiro-AgentCore repo).")
    return 0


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


def _image_files(source: Path) -> list[tuple[Path, str]]:
    """(path, name in the zip) for each file that goes into the image build, in a stable order."""
    files = []
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if path.is_dir() or rel.parts[0] not in _IMAGE_INCLUDE or path.suffix == ".pyc":
            continue
        if any(part in _IMAGE_EXCLUDE or part.startswith(".") for part in rel.parts):
            continue
        files.append((path, rel.as_posix()))
    return files


def _zip_image_source(source: Path, target: Path) -> int:
    files = _image_files(source)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.write(path, name)
    return len(files)


def steering_hashes(source: Path) -> dict[str, str]:
    """SHA-256 of each steering file that goes into the image. Some of these (kiro/steering/ubc-cic-*.md)
    are git-ignored, so the commit SHA alone doesn't say what the image contains."""
    return {name.removeprefix("steering/"): hashlib.sha256(path.read_bytes()).hexdigest()
            for path, name in _image_files(source) if name.startswith("steering/")}


def steering_digest(hashes: dict[str, str]) -> str:
    """A short hash over all steering file names and contents: 8 hex characters."""
    whole = hashlib.sha256()
    for name, digest in sorted(hashes.items()):
        whole.update(f"{name}\0{digest}\n".encode())
    return whole.hexdigest()[:8]


def admin_build_image(profile: str | None, region: str | None, prefix: str, source: str | None) -> int:
    session = _admin_session(profile, region)
    outputs = stack_outputs(session, base_stack(prefix))
    src = _find_image_source(source)
    hashes = steering_hashes(src)
    say(f"Packaging {src} ({len(hashes)} steering files):")
    for name, digest in hashes.items():
        say(f"  {digest[:12]}  steering/{name}")
    # A zip and an S3 key of its own per build: two builds started together can't swap sources.
    token = uuid.uuid4().hex
    key = f"build/{token}.zip"
    tmp = Path(config_dir()) / f"agent-image-{token}.zip"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        files = _zip_image_source(src, tmp)
        session.client("s3").upload_file(str(tmp), outputs["BucketName"], key)
    finally:
        tmp.unlink(missing_ok=True)
    say(f"Uploaded {files} files. Building on CodeBuild (arm64), usually 2 to 3 minutes...")

    git_tag = git_image_tag(src)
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
    try:
        while True:
            time.sleep(10)
            build = codebuild.batch_get_builds(ids=[build_id])["builds"][0]
            if build["currentPhase"] != phase:
                phase = build["currentPhase"]
                say(f"  {phase}")
            if build["buildStatus"] != "IN_PROGRESS":
                break
    except KeyboardInterrupt:
        say(f"\nStopped waiting. Build {build_id} keeps running on CodeBuild, and when it succeeds it "
            f"publishes the image itself. Follow it with `aws codebuild batch-get-builds --ids {build_id}`.")
        raise
    if build["buildStatus"] != "SUCCEEDED":
        logs = build.get("logs", {})
        events = session.client("logs").get_log_events(logGroupName=logs["groupName"], logStreamName=logs["streamName"],
                                                       limit=30)["events"] if logs.get("streamName") else []
        for event in events:
            say("  | " + event["message"].rstrip())
        raise KrError(f"Image build {build['buildStatus']}. The last log lines are above.")

    uri = f"{outputs['ImageRepositoryUri']}:build-{build['buildNumber']}"
    _record_published_image(session, prefix, uri)
    say(f"\nPublished {uri}.")
    if git_tag:
        say(f"Git tag: {outputs['ImageRepositoryUri']}:{git_tag}  (roll back by pinning a runtime to this tag; "
            "a clean git tag that already existed keeps its first image)")
    say("Developers pick it up with `kr upgrade` (new developers get it automatically with `kr onboard`).")
    return 0


def _record_published_image(session: boto3.Session, prefix: str, uri: str) -> None:
    """The CodeBuild project writes the parameter itself after its last push. This is the fallback for a
    project from an older base stack. It never moves the parameter to an older build than the one it holds."""
    ssm = session.client("ssm")
    name = image_parameter(prefix)
    try:
        current = ssm.get_parameter(Name=name)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        current = None
    have, ours = build_number(current), build_number(uri)
    if current == uri or (have is not None and ours is not None and have > ours):
        return
    ssm.put_parameter(Name=name, Value=uri, Type="String", Overwrite=True,
                      Description="Latest kr agent image (kr admin build-image)")


# ------------------------------------------------------------------ keys


def check_github_token(token: str) -> tuple[str, str | None]:
    """(login, expiry) for a GitHub token, or KrError if GitHub rejects it."""
    request = urllib.request.Request("https://api.github.com/user", headers={
        "Authorization": f"Bearer {token}", "User-Agent": "kr", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # nosec B310 - fixed https URL
            return json.load(response)["login"], response.headers.get("github-authentication-token-expiration")
    except urllib.error.HTTPError as error:
        raise KrError(f"GitHub rejected that token (HTTP {error.code}). Check it and try again.") from None


def _ask_secret(prompt: str) -> str:
    value = getpass.getpass(f"{prompt}: ").strip()
    if not value:
        raise KrError("Nothing entered.")
    return value


def store_keys(session: boto3.Session, names: Names, kiro_key: str | None, github_token: str | None) -> None:
    control = session.client("bedrock-agentcore-control")
    try:
        control.create_workload_identity(name=names.workload, tags={"Project": names.prefix, "Owner": names.developer})
    except control.exceptions.ConflictException:
        pass  # already exists
    except control.exceptions.ValidationException as error:
        if "already exists" not in str(error).lower():
            raise
    for provider, value in ((names.kiro_provider, kiro_key), (names.github_provider, github_token)):
        if value is None:
            continue
        try:
            control.get_api_key_credential_provider(name=provider)
            control.update_api_key_credential_provider(name=provider, apiKey=value)
            say(f"  Updated {provider}")
        except control.exceptions.ResourceNotFoundException:
            control.create_api_key_credential_provider(name=provider, apiKey=value,
                                                       tags={"Project": names.prefix, "Owner": names.developer})
            say(f"  Stored {provider}")


def _prompt_keys(github_user_hint: str | None) -> tuple[str, str, str, str | None]:
    """Ask for both keys (hidden input). KR_KIRO_API_KEY / KR_GITHUB_TOKEN skip the prompts (automation)."""
    say("Your keys go straight to AgentCore Token Vault; kr never writes them to disk.")
    kiro_key = os.environ.get("KR_KIRO_API_KEY") or _ask_secret("Kiro API key (from app.kiro.dev)")
    if not os.environ.get("KR_GITHUB_TOKEN"):
        say("GitHub fine-grained token: your own account, only the repos (forks) the agent should push to,")
        say("Contents and Pull requests read and write, everything else no access.")
    github_token = os.environ.get("KR_GITHUB_TOKEN") or _ask_secret("GitHub token")
    login, expires = check_github_token(github_token)
    say(f"  GitHub token belongs to {login}" + (f", expires {expires}" if expires else ""))
    if github_user_hint and login.lower() != github_user_hint.lower():
        say(f"  Note: you're configured as GitHub user {github_user_hint}; using {login}.")
    return kiro_key, github_token, login, expires


def cmd_keys(profile: str | None, region: str | None) -> int:
    cfg = Config.load()
    session = make_session(profile or cfg.profile, region or cfg.region)
    kiro_key, github_token, login, _ = _prompt_keys(cfg.github_user)
    store_keys(session, Names(cfg.prefix, cfg.developer), kiro_key, github_token)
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
        value = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True, check=False).stdout.strip()
    except FileNotFoundError:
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
    email = budget_email if budget_email is not None else current.get("BudgetAlertEmail", "")
    if monthly_budget == 0 and budget_email is None:
        email = ""  # switching off clears the address too
    if float(amount) > 0 and not email:
        raise KrError("--monthly-budget needs an email address for the alerts: add --budget-email you@example.com.")
    if float(amount) == 0 and email:
        raise KrError("--budget-email needs a monthly amount: add --monthly-budget <USD>.")
    return {"MonthlyBudgetUsd": amount, "BudgetAlertEmail": email}


def _deploy_developer(session: boto3.Session, names: Names, changes: dict[str, str],
                      wait: bool = True) -> DeployResult:
    keep = ["Prefix", "DeveloperName", "RuntimeName", "GitHubUsername", "GitUserName", "GitUserEmail", "ImageUri",
            "MemoryMiB", "IdleTimeoutSeconds", "MaxLifetimeSeconds", "AwsAccess", "MonthlyBudgetUsd",
            "BudgetAlertEmail", "ActivityAlarmGbHours"]
    params: dict[str, str | None] = {k: None for k in keep}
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


def check_name_is_yours(session: boto3.Session, names: Names, takeover: bool) -> None:
    """Refuse to onboard over somebody else's stack: two identities can reduce to the same short
    name (Jane.Doe and jane-doe), and onboarding would overwrite their runtime and keys."""
    if takeover or not _stack_status(session.client("cloudformation"), names.stack):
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


def cmd_onboard(profile: str | None, region: str | None, prefix: str, name: str | None, memory: int,
                idle_timeout: int, smoke_test: bool, takeover: bool = False, aws_access: str = "none",
                monthly_budget: float | None = None, budget_email: str | None = None) -> int:
    guardrails = cost_guardrail_params(monthly_budget, budget_email)  # reject bad input before any AWS call
    session = make_session(profile, region)
    if not session.region_name:
        raise KrError("No AWS Region set. Pass --region (for example ca-central-1).")
    identity = session.client("sts").get_caller_identity()
    developer = sanitize_name(name) if name else default_developer_name(session)
    names = Names(prefix, developer)
    say(f"Setting up kr for '{developer}' in account {identity['Account']}, {session.region_name}.")

    base = stack_outputs(session, base_stack(prefix))
    check_name_is_yours(session, names, takeover)  # before anything is stored or overwritten
    ssm = session.client("ssm")
    try:
        image = ssm.get_parameter(Name=image_parameter(prefix))["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        raise KrError("No agent image has been published yet. Ask your lead to run `kr admin build-image`.") from None

    kiro_key, github_token, login, _ = _prompt_keys(None)
    say("Storing keys...")
    store_keys(session, names, kiro_key, github_token)
    del kiro_key, github_token

    git_name = _git_config("user.name") or login
    git_email = _git_config("user.email") or f"{login}@users.noreply.github.com"
    say(f"Commits will be made as {git_name} <{git_email}>.")
    say("Deploying your runtime (about 3 to 5 minutes)...")
    outputs = deploy_stack(session, names.stack, _template("developer.yaml"), {
        "Prefix": prefix, "DeveloperName": developer, "RuntimeName": names.runtime, "GitHubUsername": login,
        "GitUserName": git_name, "GitUserEmail": git_email, "ImageUri": image, "MemoryMiB": str(memory),
        "IdleTimeoutSeconds": str(idle_timeout), "MaxLifetimeSeconds": "28800", "AwsAccess": aws_access,
        # None keeps an existing stack's values; omitting them would reset a re-onboarded stack to the defaults.
        "MonthlyBudgetUsd": None, "BudgetAlertEmail": None, "ActivityAlarmGbHours": None,
        **guardrails,
    }, {"Project": prefix, "Owner": developer, IDENTITY_TAG: identity_name(session)})
    ensure_log_retention(session, outputs["RuntimeArn"])

    cfg = Config(profile=profile, region=session.region_name, prefix=prefix, developer=developer, github_user=login,
                 bucket=base["BucketName"], runtime_arn=outputs["RuntimeArn"], stack=names.stack,
                 idle_timeout=idle_timeout)
    path = cfg.save()
    say(f"Saved settings to {path}.")
    if smoke_test:
        from .doctor import run_doctor

        say("\nChecking everything works...")
        run_doctor(quick=False)
        ensure_log_retention(session, outputs["RuntimeArn"])  # the group exists once a session has run
    say("\nYou're set up. Try, from a git repository:")
    say('  kr exec "npm test"        run a command on your current changes')
    say('  kr run "Fix the bug..."   give Kiro a task; it pushes a branch to your fork')
    return 0


def pinned_image_uri(latest: str, tag: str) -> str:
    """The image URI for `tag` (for example build-7 or git-1a2b3c4d5e6f) in the same repository as `latest`."""
    if tag == "latest":
        raise KrError("'latest' can't be pinned: it moves with every build, and a runtime already on that URI "
                      "is never updated. Use build-<number>, or run `kr upgrade` without --image.")
    if not re.fullmatch(r"(build-\d+|git-[0-9a-f]{12}(-s[0-9a-f]{8})?(-dirty)?)", tag):
        raise KrError(f"'{tag}' isn't an image tag kr builds. Use build-<number> or git-<12 hex characters>.")
    return f"{latest.rpartition(':')[0]}:{tag}"


def cmd_upgrade(profile: str | None, region: str | None, aws_access: str | None = None,
                monthly_budget: float | None = None, budget_email: str | None = None,
                image_tag: str | None = None, wait: bool = True) -> int:
    cfg = Config.load()
    session = make_session(profile or cfg.profile, region or cfg.region)
    names = Names(cfg.prefix, cfg.developer)
    image = session.client("ssm").get_parameter(Name=image_parameter(cfg.prefix))["Parameter"]["Value"]
    if image_tag:  # roll back (or forward) to a specific build instead of the latest
        image = pinned_image_uri(image, image_tag)
    else:  # the published image is the target; never silently move to an older build than the running one
        running, target = build_number(_stack_parameters(session, names.stack).get("ImageUri")), build_number(image)
        if running is not None and target is not None and target < running:
            raise KrError(f"Your runtime is on build-{running}, which is newer than the published build-{target}. "
                          f"Nothing was changed. To move to build-{target} anyway, run "
                          f"`kr upgrade --image build-{target}`.")
    say(f"Moving your runtime to {image} [{describe_image(session, image)}]...")
    changes = {"ImageUri": image}
    if aws_access:
        changes["AwsAccess"] = aws_access
    if monthly_budget is not None or budget_email is not None:
        changes.update(cost_guardrail_params(monthly_budget, budget_email, _stack_parameters(session, names.stack)))
    if not wait:
        result = _deploy_developer(session, names, changes, wait=False)
        if not getattr(result, "changed", True):
            say(f"Already up to date: stack {names.stack} already uses {image}. No update was started.")
            return 0
        say(f"Update started for stack {names.stack} (target image {image}). It takes about 4-5 minutes.")
        say(f"Check progress with `kr doctor` or `{stack_progress_command(names.stack, session.region_name)}`.")
        say("Log retention is set by the next `kr upgrade` without --no-wait.")
        return 0
    result = _deploy_developer(session, names, changes)
    if not getattr(result, "changed", True):
        say("Nothing to change: your runtime is already up to date.")
        return 0
    say("Done. New sessions use the new image; stop the current one with `kr stop` to switch now.")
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


def cmd_offboard(profile: str | None, region: str | None, delete_files: bool, yes: bool) -> int:
    cfg = Config.load()
    session = make_session(profile or cfg.profile, region or cfg.region)
    names = Names(cfg.prefix, cfg.developer)
    say(f"This deletes {cfg.developer}'s runtime, IAM role and Token Vault keys"
        + (", and all their files on the shared storage." if delete_files else ". Files on the shared storage are kept."))
    if not yes and input(f"Type '{cfg.developer}' to confirm: ").strip() != cfg.developer:
        raise KrError("Not confirmed; nothing was deleted.")

    # Each step runs even if an earlier one failed, and what failed is reported at the end. Nothing
    # local is removed unless everything worked, so the same command can be run again.
    problems: list[str] = []

    def attempt(what: str, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as error:  # noqa: BLE001 - report and carry on with the other steps
            problems.append(f"{what}: {error}")
            say(f"  FAILED {what}: {error}")

    cf = session.client("cloudformation")
    control = session.client("bedrock-agentcore-control")

    def delete_stack() -> None:
        if _stack_status(cf, names.stack):
            say(f"Deleting stack {names.stack}...")
            cf.delete_stack(StackName=names.stack)
            cf.get_waiter("stack_delete_complete").wait(StackName=names.stack,
                                                        WaiterConfig={"Delay": 10, "MaxAttempts": 90})

    def delete_identity(name: str, kind: str) -> None:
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

    attempt(f"stack {names.stack}", delete_stack)
    attempt("runtime log group", delete_log_group)
    for provider in (names.kiro_provider, names.github_provider):
        attempt(provider, lambda provider=provider: delete_identity(provider, "provider"))
    attempt(names.workload, lambda: delete_identity(names.workload, "identity"))
    # AgentCore also creates a workload identity for the runtime itself, named after its ID.
    attempt("runtime workload identity",
            lambda: delete_identity(cfg.runtime_arn.rsplit("/", 1)[-1], "identity"))
    if delete_files:
        s3 = session.client("s3")
        for prefix in (f"agents/users/{cfg.developer}/", f"exchange/{cfg.developer}/"):
            def purge(prefix: str = prefix) -> None:
                count, errors = _delete_prefix(s3, cfg.bucket, prefix)
                say(f"  Deleted {count} stored object versions under {prefix}")
                if errors:
                    raise KrError(f"{len(errors)} objects could not be deleted (first: {errors[0]})")
            attempt(f"files under {prefix}", purge)
    if problems:
        say(f"\nOffboarding is incomplete ({len(problems)} problem(s)). Fix the cause and run `kr offboard` again; "
            "your local settings were kept for that.")
        return 1
    for file in ("config.json", "state.json"):
        (config_dir() / file).unlink(missing_ok=True)
    say("Offboarded.")
    return 0