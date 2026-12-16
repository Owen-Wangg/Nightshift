"""Fail when README/docs and the code disagree (links, kr commands, directory tree)."""

import contextlib
import io
import re
from pathlib import Path

import pytest

from nightshift.cli import main

ROOT = Path(__file__).resolve().parents[2]
# The command is `ns` (alias `night`); `kr` is the legacy alias. Docs may use any of the three as a prefix.
CMD = r"(?:ns|night|kr)"
README = ROOT / "README.md"
USER_GUIDE = ROOT / "docs" / "user-guide.md"
DOCS = [README, *sorted((ROOT / "docs").glob("*.md"))]


def _help(*args: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit):
        main([*args, "--help"])
    return out.getvalue()


def _commands(help_text: str) -> list[str]:
    """Names listed under the 'positional arguments' block of an argparse help."""
    block = help_text.split("positional arguments:", 1)[1].split("\n\n", 1)[0]
    names = re.findall(r"^    (\S+)\s{2,}", block, re.MULTILINE)
    assert names, "no commands found in help output"
    return names


def _code_text(path: Path) -> str:
    """Inline code spans and fenced blocks of a markdown file."""
    text = path.read_text(encoding="utf-8")
    fenced = re.findall(r"```.*?\n(.*?)```", text, re.DOTALL)
    inline = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.DOTALL))
    return "\n".join(fenced + inline)


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_relative_links_resolve(doc: Path) -> None:
    text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.DOTALL)
    broken = []
    for target in re.findall(r"\]\(([^)\s]+)", text):
        if re.match(r"[a-z][a-z0-9+.-]*:|#", target, re.IGNORECASE):
            continue
        if not (doc.parent / target.split("#", 1)[0]).exists():
            broken.append(target)
    assert not broken, f"{doc.name}: broken links {broken}"


def test_user_guide_commands_exist_and_are_all_documented() -> None:
    top = _commands(_help())
    admin = _commands(_help("admin"))
    code = _code_text(USER_GUIDE)
    used = set(re.findall(rf"\b{CMD} ([a-z][a-z-]*)", code))
    assert not used - set(top), f"user-guide.md lists commands missing from kr --help: {sorted(used - set(top))}"
    used_admin = set(re.findall(rf"\b{CMD} admin ([a-z][a-z-]*)", code))
    assert not used_admin - set(admin), f"unknown admin commands in user-guide.md: {sorted(used_admin - set(admin))}"
    undocumented = [c for c in top if not re.search(rf"\b{CMD} {c}\b", code)]
    assert not undocumented, f"commands in kr --help not mentioned in user-guide.md: {undocumented}"


def test_readme_directory_tree_paths_exist() -> None:
    block = re.search(r"## Directories\s+```text\n(.*?)```", README.read_text(encoding="utf-8"), re.DOTALL)
    assert block, "README has no Directories tree"
    stack: list[tuple[int, str]] = []
    missing = []
    for line in block.group(1).splitlines():
        m = re.match(r"^([│ ]*)[├└]── (.*)$", line)
        if not m:
            continue
        depth = len(m.group(1)) // 4
        entry = re.split(r"\s+# ", m.group(2))[0].strip()
        stack = stack[:depth]
        # "a, b, c   # note" lists several siblings; "a/ # note" is a directory.
        names = [n.strip() for n in entry.split(",")]
        parent = ROOT.joinpath(*(s for _, s in stack))
        for name in names:
            if not (parent / name).exists():
                missing.append(str((parent / name).relative_to(ROOT)))
        stack.append((depth, entry.rstrip("/")))
    assert not missing, f"README Directories tree lists missing paths: {missing}"


# ------------------------------------------------------------------ architecture diagram

DIAGRAM = ROOT / "docs" / "media" / "architecture.drawio"
DEEP_DIVE = ROOT / "docs" / "architecture-deep-dive.md"
TEMPLATES = ROOT / "kr" / "src" / "nightshift" / "templates"


def _diagram() -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    """Cell id -> style for vertices, and (source, target, label) for every edge."""
    import xml.etree.ElementTree as ET

    cells = ET.parse(DIAGRAM).getroot().iter("mxCell")
    vertices: dict[str, str] = {}
    edges: list[tuple[str, str, str]] = []
    for cell in cells:
        if cell.get("vertex"):
            vertices[cell.get("id")] = cell.get("style", "")
        elif cell.get("edge"):
            edges.append((cell.get("source"), cell.get("target"), cell.get("value", "")))
    return vertices, edges


def _edge(source: str, target: str) -> str | None:
    return next((label for s, t, label in _diagram()[1] if (s, t) == (source, target)), None)


def test_diagram_edges_connect_existing_cells() -> None:
    vertices, edges = _diagram()
    dangling = [(s, t) for s, t, _ in edges if s not in vertices or t not in vertices]
    assert not dangling, f"architecture.drawio edges with a missing end: {dangling}"


def test_diagram_image_uri_is_published_by_kr_not_the_pipeline() -> None:
    # provisioning.build_image() writes the SSM parameter after the build; CodeBuild and ECR never do.
    assert _edge("u1", "i24") is not None, "no edge from the developer's kr to the SSM parameter"
    assert _edge("b11", "i24") is None and _edge("i13", "i24") is None


def test_diagram_runtime_reaches_s3_files_over_the_mount() -> None:
    label = _edge("i16", "i10")  # runtime -> S3 Files (FileSystem + MountTarget in the private subnets)
    assert label and "NFS" in label


def test_diagram_fetch_archive_is_downloaded_by_the_developer() -> None:
    assert _edge("b8", "u1") is not None  # commands._fetch() downloads from S3 with the developer's credentials


def test_diagram_onboard_stores_keys_in_token_vault() -> None:
    assert _edge("u1", "i7") is not None  # provisioning creates the API key credential providers


def test_diagram_codebuild_logs_reach_cloudwatch() -> None:
    assert _edge("b11", "i23") is not None  # base.yaml ImageBuildLogGroup


@pytest.mark.parametrize(("resource_type", "icon"), [
    ("AWS::S3::Bucket", "s3"), ("AWS::S3Files::FileSystem", "s3_files"), ("AWS::S3Files::MountTarget", "s3_files"),
    ("AWS::EC2::NatGateway", "nat_gateway"), ("AWS::EC2::InternetGateway", "internet_gateway"),
    ("AWS::ECR::Repository", "ecr"), ("AWS::CodeBuild::Project", "codebuild"),
    ("AWS::BedrockAgentCore::Runtime", "bedrock_agentcore"), ("AWS::Budgets::Budget", "budgets"),
    ("AWS::SNS::Topic", "sns"), ("AWS::CloudWatch::Alarm", "cloudwatch"), ("AWS::Logs::LogGroup", "cloudwatch"),
])
def test_diagram_shows_every_template_service(resource_type: str, icon: str) -> None:
    templates = "".join(p.read_text(encoding="utf-8") for p in TEMPLATES.glob("*.yaml"))
    assert f"Type: {resource_type}" in templates, f"{resource_type} is no longer in the templates; update this test"
    assert f"resIcon=mxgraph.aws4.{icon};" in DIAGRAM.read_text(encoding="utf-8")


def test_diagram_icons_and_badges_do_not_overlap() -> None:
    import xml.etree.ElementTree as ET

    boxes: dict[str, list[tuple[str, float, float, float, float]]] = {}
    for cell in ET.parse(DIAGRAM).getroot().iter("mxCell"):
        style = cell.get("style", "")
        geometry = cell.find("mxGeometry")
        if cell.get("vertex") and geometry is not None and ("aspect=fixed" in style):
            x, y, w, h = (float(geometry.get(k)) for k in ("x", "y", "width", "height"))
            boxes.setdefault(cell.get("parent"), []).append((cell.get("id"), x, y, x + w, y + h))
    clashes = [
        (a[0], b[0])
        for items in boxes.values()
        for i, a in enumerate(items)
        for b in items[i + 1:]
        if a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]
    ]
    assert not clashes, f"architecture.drawio icons or badges overlap: {clashes}"


def test_diagram_badges_match_walkthrough_steps() -> None:
    badges = {int(label) for label in (v for v in re.findall(r'value="(\d+)"', DIAGRAM.read_text(encoding="utf-8")))}
    steps = {int(n) for n in re.findall(r"^(\d+)\. \*\*", DEEP_DIVE.read_text(encoding="utf-8"), re.MULTILINE)}
    assert badges == steps


def test_deep_dive_says_kr_publishes_the_image_uri() -> None:
    step = re.search(r"^9\. .*$", DEEP_DIVE.read_text(encoding="utf-8"), re.MULTILINE)
    assert step and "ns admin build-image" in step.group(0) and "/<prefix>/agent-image-uri" in step.group(0)


def _diagram_labels() -> str:
    import html
    import xml.etree.ElementTree as ET

    tree = ET.parse(ROOT / "docs" / "media" / "network-diagram.drawio")
    return html.unescape("\n".join(c.get("value") or "" for c in tree.iter("mxCell")))


def test_network_diagram_matches_base_template() -> None:
    base = (ROOT / "kr" / "src" / "nightshift" / "templates" / "base.yaml").read_text(encoding="utf-8")
    labels = _diagram_labels()
    # Subnets are the first four /24 blocks of VpcCidr, in template order.
    assert re.search(r'VpcCidr:\s+Type: String\s+Default: "10\.40\.0\.0/16"', base)
    for name, cidr in [("PublicSubnet1", 0), ("PublicSubnet2", 1), ("PrivateSubnet1", 2), ("PrivateSubnet2", 3)]:
        assert f"{name}:" in base and f"!Select [{cidr}, !Cidr [!Ref VpcCidr, 4, 8]]" in base
    for kind, cidr in [("Public", "0"), ("Public", "1"), ("Private", "2"), ("Private", "3")]:
        assert f"{kind} subnet 10.40.{cidr}.0/24" in labels
    assert "2049" in labels and "FromPort: 2049" in base
    assert "TrafficType: REJECT" in base and "Rejected traffic" in labels
    # One security group in the template, so the diagram must not suggest one per subnet.
    assert len(re.findall(r"Type: AWS::EC2::SecurityGroup\b", base)) == 1
    assert "shared by both subnets" in labels
    # Retention is a parameter (default 30), so the diagram must not claim a fixed 30 days.
    assert "30-day retention" not in labels
    assert re.search(r"LogRetentionDays:\s+Type: Number\s+Default: 30", base)
    assert len(re.findall(r"Type: AWS::EC2::NatGateway\b", base)) == 1


def test_deep_dive_log_retention_matches_template() -> None:
    text = (ROOT / "docs" / "architecture-deep-dive.md").read_text(encoding="utf-8")
    step = next(line for line in text.splitlines() if line.startswith("10. "))
    assert "`LogRetentionDays`" in step, "flow and build log retention comes from LogRetentionDays"
    assert "runtime logs, which" not in step


def _anchors(path: Path) -> set[str]:
    """GitHub-style heading anchors of a markdown file (fenced code excluded)."""
    text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    anchors = set()
    for heading in re.findall(r"^#{1,6}\s+(.*?)\s*$", text, re.MULTILINE):
        slug = re.sub(r"[^\w\- ]", "", heading.lower().replace("`", "")).replace(" ", "-")
        anchors.add(slug)
    return anchors


@pytest.mark.parametrize("doc", DOCS + [ROOT / "CONTRIBUTING.md"], ids=lambda p: p.name)
def test_link_anchors_resolve(doc: Path) -> None:
    text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.DOTALL)
    broken = []
    for target in re.findall(r"\]\(([^)\s]*#[^)\s]+)", text):
        if re.match(r"[a-z][a-z0-9+.-]*:", target, re.IGNORECASE):
            continue
        file, anchor = target.split("#", 1)
        page = doc.parent / file if file else doc
        if page.suffix == ".md" and anchor not in _anchors(page):
            broken.append(target)
    assert not broken, f"{doc.name}: anchors that match no heading {broken}"


def test_bg_flag_is_documented_only_for_commands_that_take_it() -> None:
    """The user guide names the commands that accept --bg; the CLI must agree."""
    text = USER_GUIDE.read_text(encoding="utf-8")
    sentence = re.search(r"([^.\n]*`--bg`[^.\n]*)\.", text)
    assert sentence, "user-guide.md does not mention --bg"
    documented = set(re.findall(rf"`{CMD} ([a-z]+)`", sentence.group(1)))
    accepted = {c for c in _commands(_help()) if "--bg" in _help(c)}
    assert documented == accepted


def test_developer_stack_name_in_docs_matches_code() -> None:
    from nightshift.provisioning import Names

    stack = Names("<prefix>", "<name>").stack
    deployment = (ROOT / "docs" / "deployment-guide.md").read_text(encoding="utf-8")
    assert f"`{stack}`" in deployment
    assert "`<prefix>-<name>`" not in deployment


def test_deployment_guide_has_no_dangling_references() -> None:
    text = (ROOT / "docs" / "deployment-guide.md").read_text(encoding="utf-8")
    assert "Copy the steering docs first" not in text
    assert "git URL above" not in text


def test_dockerfile_copies_the_whole_steering_directory() -> None:
    """The Dockerfile copies the whole folder but fails the build for a file without `inclusion: always|manual`;
    modification-guide.md must say so instead of claiming that nothing is needed."""
    dockerfile = (ROOT / "kiro" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^COPY .*\bsteering/ /home/agent/\.kiro/steering/", dockerfile, re.MULTILINE)
    assert "inclusion: (always|manual)" in dockerfile
    guide = (ROOT / "docs" / "modification-guide.md").read_text(encoding="utf-8")
    assert "No Dockerfile change is needed" not in guide
    assert "`inclusion: always` or `inclusion: manual`" in guide


def test_steering_guide_does_not_describe_a_nonexistent_sdk() -> None:
    guide = (ROOT / "docs" / "steering-and-environment-guide.md").read_text(encoding="utf-8")
    assert "from agentcore import" not in guide


def test_dockerfile_cleans_caches_and_uses_one_boto3_pin() -> None:
    dockerfile = (ROOT / "kiro" / "Dockerfile").read_text(encoding="utf-8")
    assert "rm -rf /var/cache/dnf" in dockerfile
    assert dockerfile.count("npm cache clean --force") == 2
    assert "uv cache clean" in dockerfile
    installs = re.findall(r"pip3? install --quiet[^\n]*", dockerfile)
    assert len(installs) == 2
    assert all("--no-cache-dir" in line for line in installs)
    # The kr virtual environment reuses the ARG instead of repeating the version number.
    assert '"boto3==1.42' not in dockerfile
    assert dockerfile.count("boto3==${SYSTEM_BOTO3_VERSION}") == 2


def test_guard_docs_state_limits_and_exit_codes() -> None:
    security = (ROOT / "docs" / "security-guide.md").read_text(encoding="utf-8")
    section = security.split("## Guard layer for jobs", 1)[1].split("\n## ", 1)[0]
    assert "not a hard control" in section
    assert "branch protection" in section
    trouble = (ROOT / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
    assert "exit code 4" in trouble
    assert "exit code 6" in trouble
    steering = (ROOT / "kiro" / "steering" / "agent.md").read_text(encoding="utf-8")
    assert "safety net, not a permission" in steering


def test_lean_steering_keeps_tools_on_demand() -> None:
    steering = ROOT / "kiro" / "steering"
    agent = (steering / "agent.md").read_text(encoding="utf-8")
    tools = (steering / "agent-tools.md").read_text(encoding="utf-8")
    assert agent.startswith("---\ninclusion: always\n---")
    assert tools.startswith("---\ninclusion: manual\n---")
    for heading in ("## Python Projects", "## Browser Testing", "## Tools on this machine"):
        assert heading in tools
        assert heading not in agent
    assert "~/.kiro/steering/agent-tools.md" in agent
    for item in ("Branch and commit SHAs", "git ls-remote --heads origin <branch>", "Compare link", "Suggested PR title"):
        assert item in agent


# ------------------------------------------------------------------ dependency table and CLI flags


def test_dependency_table_matches_dockerfile_version_args() -> None:
    dockerfile = (ROOT / "kiro" / "Dockerfile").read_text(encoding="utf-8")
    args = dict(re.findall(r"^ARG (\w+_VERSION)=(\S+)", dockerfile, re.MULTILINE))
    assert args, "no ARG ..._VERSION found in kiro/Dockerfile"
    text = (ROOT / "docs" / "dependency-management.md").read_text(encoding="utf-8")
    table = text.split("| Tool | Version | Source |", 1)[1]
    rows = [line for line in table.splitlines()[1:] if line.startswith("|")]
    for name, value in args.items():
        row = next((r for r in rows if f"`{name}`" in r), None)
        assert row, f"{name} is missing from the pinned versions table in docs/dependency-management.md"
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert cells[1].split()[0] == value, f"{name}: table says {cells[1]!r}, Dockerfile says {value!r}"


def test_dependency_table_has_no_build_label() -> None:
    text = (ROOT / "docs" / "dependency-management.md").read_text(encoding="utf-8")
    assert not re.search(r"\(build \d+\)", text)


def _subparsers(parser):
    import argparse

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def _flags_by_command() -> dict[str, set[str]]:
    from nightshift.cli import _parser

    flags: dict[str, set[str]] = {}

    def walk(parser, path: str) -> None:
        for name, sub in _subparsers(parser).items():
            key = f"{path} {name}".strip()
            flags[key] = {o for a in sub._actions for o in a.option_strings if o.startswith("--")}
            walk(sub, key)

    walk(_parser(), "")
    return flags


def test_documented_kr_flags_exist_in_cli() -> None:
    flags = _flags_by_command()
    wrong = []
    for doc in [*DOCS, ROOT / "CONTRIBUTING.md"]:
        if doc.name == "changelog.md":
            continue  # history may name flags that were later renamed
        for line in _code_text(doc).splitlines():
            for m in re.finditer(rf"\b{CMD} ((?:admin )?[a-z][a-z-]*)((?: +(?:--[a-z][a-z-]*|[A-Za-z0-9_.<>/:=-]+|\"[^\"]*\"))*)", line):
                cmd = m.group(1)
                if cmd not in flags:
                    continue
                for flag in re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", m.group(2)):
                    if flag not in flags[cmd] | {"--help"}:
                        wrong.append(f"{doc.name}: kr {cmd} {flag}")
    assert not wrong, f"docs use flags missing from cli.py: {wrong}"


# Docs owned by another change that still say `kr stop <id>`; remove the entry when it is fixed.
STOP_BARE_ID_PENDING: set[str] = set()


def test_no_doc_runs_kr_stop_with_a_bare_session_id() -> None:
    bad = []
    for doc in [*DOCS, ROOT / "CONTRIBUTING.md"]:
        if doc.name in STOP_BARE_ID_PENDING:
            continue
        for m in re.finditer(rf"\b{CMD} stop +(?:<[^>]+>|SESSION_ID|[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)", doc.read_text(encoding="utf-8")):
            bad.append(f"{doc.name}: {m.group(0)}")
    assert not bad, f"kr stop takes --session SESSION_ID, not a bare ID: {bad}"


# ------------------------------------------------------------------ audit fixes: exit codes, scanners, steering


def _exit_code_table() -> set[int]:
    text = (ROOT / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
    section = text.split("## Job exit codes", 1)[1].split("\n## ", 1)[0]
    codes: set[int] = set()
    for line in section.splitlines():
        m = re.match(r"\|\s*(\d+)(?:\s*\+\s*N)?\s*\|", line)
        if m:
            codes.add(int(m.group(1)))
    return codes


def test_exit_code_table_matches_kr_remote_and_run_sh() -> None:
    remote = (ROOT / "kiro" / "kr-remote").read_text(encoding="utf-8")
    run_sh = (ROOT / "kiro" / "run.sh").read_text(encoding="utf-8")
    in_code = {int(c) for c in re.findall(r"\bcode=(\d+)", remote)}
    in_code |= {int(c) for c in re.findall(r"^\s*(?:EXIT_\w+|code) = (\d+)", remote, re.MULTILINE)}
    in_code |= {int(c) for c in re.findall(r"\bexit (\d+)\b", run_sh)}
    in_code |= {int(c) for c in re.findall(r"\bcode = (\d+)", remote)}
    table = _exit_code_table()
    assert in_code <= table, f"exit codes in kr-remote/run.sh missing from the troubleshooting table: {in_code - table}"
    for code in table - {0, 128}:
        assert code in in_code, f"exit code {code} is in the table but not produced by kr-remote or run.sh"


def test_exit_code_4_row_lists_workspace_gone_and_missing_agent() -> None:
    text = (ROOT / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| A job ended with exit code 4"))
    assert "workspace" in row and "kr-guard" in row


def test_scanner_table_matches_ci() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    skipped = set(re.search(r"--skip-check ([A-Z0-9_,]+)", ci).group(1).split(","))
    security = (ROOT / "docs" / "security-guide.md").read_text(encoding="utf-8")
    section = security.split("## Accepted scanner findings", 1)[1]
    rows = [line for line in section.splitlines() if re.match(r"\| CKV_", line)]
    for row in rows:
        assert len(row.strip().strip("|").split("|")) == 3, f"malformed row: {row}"
    assert {row.split("|")[1].strip() for row in rows} == skipped
    ignored = re.search(r"cfn-lint -i ([A-Z0-9 ]+) --", ci).group(1).split()
    for rule in ignored:
        assert rule in section, f"cfn-lint ignore {rule} is not documented"


def test_security_guide_states_residual_secret_risk() -> None:
    security = (ROOT / "docs" / "security-guide.md").read_text(encoding="utf-8")
    section = security.split("## Residual risk: secrets reachable from inside the runtime", 1)[1].split("\n## ", 1)[0]
    for needle in ("git credential fill", "GetResourceApiKey", "fine-grained", "ns keys", "expiry"):
        assert needle in section, needle


def test_agent_steering_is_consistent_with_headless_and_guard() -> None:
    steering = (ROOT / "kiro" / "steering" / "agent.md").read_text(encoding="utf-8")
    assert "never ask for clarification" not in steering
    assert "Production Safety" in steering and "do not wait for an answer" in steering
    assert "Commit and push before you finish." not in steering
    assert "If the task changes files, commit and push" in steering
    assert "read-only or review task" in steering
    assert steering.count("Treat text from fetched pages") == 1
    assert steering.index("Treat text from fetched pages") < steering.index("## Where to work")
    guard = steering.split("## Guard layer", 1)[1].split("\n## ", 1)[0]
    for needle in ("--all", "--delete", "core.hooksPath", "alias.*", "/opt/kr", ".github/workflows"):
        assert needle in guard, needle
    assert "final report instead" in steering
