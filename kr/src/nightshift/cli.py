"""kr command-line interface."""

from __future__ import annotations

import argparse
import difflib
import math
import os
import re
import shlex
import sys
import threading

from . import __version__
from .aws import login_hint
from .config import ENGINES, IDLE_TIMEOUT_RANGE, Config, KrError, default_engine, save_engine, strip_urls

ROLE_CHOICES = ("ceo", "board", "dev", "qa", "research", "ops", "judge")  # same as commands.ROLE_CHOICES

def _port(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid port: {text!r}") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError(f"port must be 0-65535, got {value}")
    return value


def _minutes(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be a finite number, got {text!r}")
    return value


def _idle_timeout(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number of seconds: {text!r}") from None
    low, high = IDLE_TIMEOUT_RANGE
    if not low <= value <= high:
        raise argparse.ArgumentTypeError(f"must be between {low} and {high} seconds, got {value}")
    return value


def _budget(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid amount: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"must be a finite amount of 0 or more, got {text!r}")
    return value


def _positive_usd(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid amount: {text!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be a number above 0, got {text!r}")
    return value


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


EXAMPLES = """\
everyday:
  ns exec "npm test"                 run a command on your current changes (no AI, so no agent cost)
  ns exec "npm ci && npm run build" --fetch dist
  ns run "Fix the flaky login test"  give the agent a task; it pushes an agent/* branch to your fork
  ns shard --jobs 4 -- pytest -q tests   split a pytest run by file across 4 microVMs, one table, one exit code
  ns fan prompts.txt                 start one background ns run per line (max 8; --max-jobs N)
  ns merge 'agent/office-*' --test "npm test"   merge many branches deterministically, test, push one branch
  ns eval list | setup | run         measure the agent on fixture tasks, graded by hidden tests (from a checkout)
  ns flow flow.yaml --dry-run        check a plan-work-test-review-integrate manifest and print its plan
  ns resume "Also add a test"        follow up on the last task
  ns status                          list your jobs (--running, --failed to narrow)
  ns cancel [JOB]                    stop one job and leave the session and other jobs running
  ns office                          watch your jobs as characters in a local pixel-art office
  ns logs [JOB]                      follow a job's output
  ns attach                          live agent session (Ctrl+B then D to detach)
  ns fan prompts.txt --stop-when-done   ... and stop the session once every job has finished
  ns fan prompts.txt --wait --report    ... wait for them (session keeps running), print each result as it ends
  ns wait JOB... --report [--tail N]    wait; per job print exit code, pushed branch, summary, last N log lines
  ns sessions                        list the sessions ns started and which are probably alive
  ns stop                            end the session so it stops billing (--all: every tracked session)

setup:
  ns onboard                         set up your own runtime (once per developer)
  ns doctor                          check everything and say what to fix
  ns whoami                          show the profile, region, stack and session ns will use
  ns migrate [--apply]               copy settings from ~/.kiro-remote to ~/.nightshift (dry run by default)
  ns keys | ns upgrade | ns offboard
  ns engine [claude|kiro]            show or save the default agent engine (--engine on run, fan, resume overrides)
  ns completion bash                 tab completion: ns completion bash >> ~/.bashrc  (zsh works too)
  ns admin deploy-base | ns admin build-image   (once per account, by a lead)
"""


_COMMAND_NAMES = ("ns", "night", "kr")  # the console scripts in pyproject.toml; all start the same program


def _prog() -> str:
    """The name this program was started as (ns, night or kr), so usage and --version show what you typed."""
    name = os.path.splitext(re.split(r"[\\/]", sys.argv[0] or "")[-1])[0].lower()  # both separators, on any OS
    return name if name in _COMMAND_NAMES else "ns"


class _KrParser(argparse.ArgumentParser):
    """argparse that adds "Did you mean ...?" to a mistyped command (Python before 3.14 does not)."""

    def error(self, message: str):
        found = re.search(r"invalid choice: '([^']*)' \(choose from (.*)\)$", message)
        if found:
            options = [part.strip().strip("'") for part in found.group(2).split(",")]
            close = difflib.get_close_matches(found.group(1), options, n=1)
            if close:
                message += f". Did you mean '{close[0]}'?"
        super().error(message)


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--profile", help="AWS profile (default: the one saved by ns onboard; $AWS_PROFILE overrides both)")
    common.add_argument("--region", help="AWS Region (default: the one saved by ns onboard)")

    parser = _KrParser(prog=_prog(), description="Run AI agent tasks (Claude Code or Kiro) and ordinary commands on Amazon "
                                     "Bedrock AgentCore instead of your laptop.", epilog=EXAMPLES,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"{parser.prog} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    p = sub.add_parser("run", parents=[common], help="Give the agent a task in a fresh copy of the repository")
    p.add_argument("prompt")
    p.add_argument("--repo", help="owner/name or GitHub URL (default: the repository you're in)")
    p.add_argument("--base", help="Branch to start from (default: the repository's default branch)")
    p.add_argument("--model", help="claude: sonnet, haiku or opus; kiro: a Kiro model id such as claude-sonnet-4-5 (default: auto)")
    p.add_argument("--engine", choices=ENGINES, help="Agent engine: claude (default) or kiro. Default: $KR_ENGINE, else the one saved by ns engine")
    p.add_argument("--bg", action="store_true", help="Start and return; watch later with ns logs")
    p.add_argument("--new-session", action="store_true", help="Use a separate microVM")
    p.add_argument("--protect-tests", action="store_true",
                   help="Also block edits to existing test files (safety net, not a permission boundary)")
    p.add_argument("--role", choices=ROLE_CHOICES, help="Office role of the job: ceo, board, dev, qa, research, ops or judge "
                   "(judge is stored as board). Shown by ns office")
    p.add_argument("--max-usd", type=_positive_usd, metavar="N",
                   help="claude only: stop the job when its estimated model spend reaches N US dollars "
                   "(default: the stack's JobMaxUsd, 20)")

    p = sub.add_parser("fan", parents=[common], help="Start one background ns run per line of a prompt file")
    p.add_argument("prompt_file", metavar="PROMPT_FILE", help="One prompt per line ('-' reads standard input)")
    p.add_argument("--repo", help="owner/name or GitHub URL (default: the repository you're in)")
    p.add_argument("--base", help="Branch to start from (default: the repository's default branch)")
    p.add_argument("--model", help="claude: sonnet, haiku or opus; kiro: a Kiro model id such as claude-sonnet-4-5 (default: auto)")
    p.add_argument("--engine", choices=ENGINES, help="Agent engine: claude (default) or kiro. Default: $KR_ENGINE, else the one saved by ns engine")
    p.add_argument("--max-jobs", type=_positive_int, default=8, metavar="N",
                   help="Refuse more than N prompts (default: 8; raise it on purpose)")
    p.add_argument("--stop-when-done", action="store_true",
                   help="Wait until every job has finished (reads S3, Ctrl+C stops waiting), then stop the session")
    p.add_argument("--wait", action="store_true",
                   help="Wait for the jobs it started (reads S3; the session keeps running); exit like ns wait")
    p.add_argument("--report", action="store_true",
                   help="With --wait: as each job ends print its id, exit code, pushed branch, summary line and log tail")
    p.add_argument("--tail", type=_positive_int, default=20, metavar="N",
                   help="With --report: log lines to print per job (default: 20)")
    p.add_argument("--timeout", type=_minutes, metavar="MINUTES",
                   help="With --stop-when-done: stop waiting after this long and leave the session running "
                   "(default: 450, the 7 h 30 min default job limit)")
    p.add_argument("--allow-overlap", action="store_true",
                   help="Start even when lines declare overlapping [files: ...] (default: refuse)")
    p.add_argument("--max-usd", type=_positive_usd, metavar="N",
                   help="claude only: stop the job when its estimated model spend reaches N US dollars "
                   "(default: the stack's JobMaxUsd, 20)")
    p.add_argument("--new-session", action="store_true", help="Use a separate microVM")
    p.add_argument("--protect-tests", action="store_true",
                   help="Also block edits to existing test files (safety net, not a permission boundary)")
    p.add_argument("--role", choices=ROLE_CHOICES, help="Office role of the job: ceo, board, dev, qa, research, ops or judge "
                   "(judge is stored as board). Shown by ns office")

    p = sub.add_parser("flow", parents=[common], help="Run plan, work, test, review, fix and integrate from a manifest")
    p.add_argument("manifest", metavar="MANIFEST", help="YAML (or JSON) manifest file")
    p.add_argument("--repo", help="owner/name or GitHub URL (default: the repository you're in)")
    p.add_argument("--max-jobs", type=int, default=None, metavar="N",
                   help="Refuse a flow that needs more than N jobs, and stop it at N (default: 8; raise it on purpose)")
    p.add_argument("--dry-run", action="store_true", help="Check the manifest and print the plan; start nothing")
    p.add_argument("--resolve", action="store_true",
                   help="Integrate with an agent job that may resolve conflicts (default: the deterministic ns merge script)")
    p.add_argument("--engine", choices=ENGINES, help="Engine of every agent job; replaces the manifest's top-level "
                   "engine (an engine on a task, planner or reviewer still wins)")
    p.add_argument("--model", help="Model of every agent job (claude: sonnet, haiku or opus)")
    p.add_argument("--protect-tests", action="store_true",
                   help="Also block edits to existing test files in every agent job")

    p = sub.add_parser("merge", parents=[common], help="Merge many agent/* branches into one tested integration branch")
    p.add_argument("branches", nargs="+", metavar="BRANCH_OR_GLOB", help="Branches of your fork; globs like 'agent/office-*' work")
    p.add_argument("--base", default="main", help="Branch to start the integration branch from (default: main)")
    p.add_argument("--into", help="Integration branch: agent/integration-NAME or integration/NAME (default: a timestamped name)")
    p.add_argument("--test", metavar="CMD", help="Command to run on the merged branch; the push happens only if it passes")
    p.add_argument("--resolve", action="store_true", help="If conflicts remain, start one ns run agent to resolve them")
    p.add_argument("--repo", help="owner/name or GitHub URL (default: the repository you're in)")
    p.add_argument("--new-session", action="store_true", help="Use a separate microVM")

    p = sub.add_parser("ship", parents=[common], help="ns merge, then PR, merge, update main and delete merged branches")
    p.add_argument("branches", nargs="+", metavar="BRANCH_OR_GLOB", help="Branches of your fork; globs like 'agent/office-*' work")
    p.add_argument("--into", required=True, metavar="integration/NAME", help="Integration branch: agent/integration-NAME or integration/NAME")
    p.add_argument("--test", metavar="CMD", help="Command to run on the merged branch; nothing ships if it fails (required unless --no-test)")
    p.add_argument("--no-test", action="store_true", help="Ship without running tests (warns; the PR body says so). Excludes --test")
    p.add_argument("--title", metavar="T", help="Title of the pull request (default: Merge <integration branch>)")
    p.add_argument("--upstream", metavar="OWNER/NAME", help="Upstream repository (default: the parent of the fork, from gh)")
    p.add_argument("--dry-run", action="store_true", help="Print the steps; change nothing")
    p.add_argument("--new-session", action="store_true", help="Use a separate microVM")

    p = sub.add_parser("resume", parents=[common], help="Follow up on an earlier ns run, same conversation")
    p.add_argument("args", nargs="*", metavar="[JOB] PROMPT")
    p.add_argument("--model", help="claude: sonnet, haiku or opus; kiro: a Kiro model id such as claude-sonnet-4-5 (default: auto)")
    p.add_argument("--engine", choices=ENGINES, help="Agent engine: claude or kiro (default: the engine of the job being resumed; "
                   "the other engine hands the task over: ns resume JOB --engine OTHER [PROMPT], fresh conversation, same branch; "
                   "the handoff keeps the old job's --protect-tests and --role)")
    p.add_argument("--max-usd", type=_positive_usd, metavar="N",
                   help="claude only: stop the job when its estimated model spend reaches N US dollars "
                   "(default: the stack's JobMaxUsd, 20)")
    p.add_argument("--bg", action="store_true", help="Start and return; watch later with ns logs")
    p.add_argument("--protect-tests", action="store_true",
                   help="Also block edits to existing test files (safety net, not a permission boundary)")
    p.add_argument("--role", choices=ROLE_CHOICES, help="Office role of the job: ceo, board, dev, qa, research, ops or judge "
                   "(judge is stored as board). Shown by ns office")

    p = sub.add_parser("exec", parents=[common], help="Run a shell command on your current local changes")
    p.add_argument("shell_command", metavar="COMMAND")
    p.add_argument("--fetch", action="append", default=[], metavar="PATH",
                   help="Download this file or folder from the workspace afterwards (repeatable)")
    p.add_argument("--full", action="store_true", help="Send the whole git history up front instead of just your changes (ns falls back to this, and then to files only, automatically)")
    p.add_argument("--bg", action="store_true")
    p.add_argument("--new-session", action="store_true")

    p = sub.add_parser("shard", parents=[common], help="Split a pytest command by test file across several microVMs")
    p.add_argument("--jobs", type=_positive_int, required=True, metavar="N", help="Number of microVMs (1-32)")
    p.add_argument("--full", action="store_true", help="Send the whole git history up front (as ns exec --full)")
    p.add_argument("--weights", metavar="FILE", help="JSON file of seconds per test file (default: .kr-shard-weights.json)")
    p.add_argument("--write-weights", nargs="?", const="", metavar="FILE",
                   help="Measure test times in this run and write them (default file: .kr-shard-weights.json)")
    p.add_argument("--timeout", type=float, default=60.0, metavar="MINUTES", help="Give up on a shard after this long (default 60)")
    p.add_argument("--keep-sessions", action="store_true", help="Don't stop the sessions afterwards (they keep billing)")
    p.add_argument("shard_command", nargs="+", metavar="COMMAND", help="After --: the pytest command (or one quoted string)")

    p = sub.add_parser("logs", parents=[common], help="Follow a job's output (default: the latest job)",
                       description="Follow a job's output (default: the latest job). Exit code: the job's own "
                       "(128+n for a signal), 125 when the job was stopped before it finished (its session ended), "
                       "2 on a ns error.")
    p.add_argument("job", nargs="?")
    p.add_argument("--no-follow", action="store_true", help="Print what's there and return")

    p = sub.add_parser("status", parents=[common], help="List your recent jobs")
    p.add_argument("--running", action="store_true", help="Only jobs that are running")
    p.add_argument("--failed", action="store_true", help="Only jobs that failed or were stopped")
    p.add_argument("--json", action="store_true", help="Print a JSON array on stdout")

    p = sub.add_parser("wait", parents=[common], help="Wait until jobs end; exit 0 only if all exited 0",
                       description="Wait until jobs end. Exit code: 0 all ended jobs exited 0, 1 a job failed, "
                       "125 no job failed but one was stopped (its session ended), 124 timeout, 130 Ctrl+C, "
                       "2 ns error (for example an expired AWS login).")
    p.add_argument("jobs", nargs="*", metavar="JOB", help="Job IDs or their last 4 characters")
    p.add_argument("--all-running", action="store_true", help="Also wait for every job that is running now")
    p.add_argument("--any", action="store_true", help="Return as soon as one job has ended")
    p.add_argument("--timeout", type=_minutes, metavar="MIN", help="Stop waiting after this many minutes (exit 124)")
    p.add_argument("--report", action="store_true",
                   help="As each job ends print once its id, exit code, pushed branch, first summary line and log tail")
    p.add_argument("--tail", type=_positive_int, default=20, metavar="N",
                   help="With --report: log lines to print per job (default: 20)")

    p = sub.add_parser("cancel", parents=[common], help="Stop one job (default: the latest); other jobs keep running")
    p.add_argument("job", nargs="?", help="Job ID or its last 4 characters")

    p = sub.add_parser("engine", help="Show or save the default agent engine (claude or kiro)")
    p.add_argument("engine", nargs="?", choices=ENGINES, help="Save this engine as the default "
                   "(without it: show the current default and where it comes from)")

    sub.add_parser("whoami", parents=[common], help="Show the profile, region, stack and session ns uses")

    p = sub.add_parser("migrate", help="Copy settings from ~/.kiro-remote to ~/.nightshift (dry run unless --apply)")
    p.add_argument("--apply", action="store_true", help="Copy the files; without it only print what would be copied")

    p = sub.add_parser("completion", help="Print a shell completion script (bash or zsh)")
    p.add_argument("shell", choices=["bash", "zsh"])

    p = sub.add_parser("office", parents=[common], help="Open a local pixel-art office that shows your jobs")
    p.add_argument("--port", type=_port, default=0, metavar="N", help="Port on 127.0.0.1 (default: a random free port)")
    p.add_argument("--no-browser", action="store_true", help="Print the URL and don't open the browser")
    p.add_argument("--limit", type=int, default=30, metavar="N", help="Show the newest N jobs (1-100, default 30)")

    p = sub.add_parser("fetch", parents=[common], help="Download files from a job's workspace")
    p.add_argument("paths", nargs="+", metavar="PATH",
                   help="Relative to the workspace, or an absolute path under /mnt/s3files")
    p.add_argument("--job", help="Job ID or its last 4 characters (default: the latest job)")
    p.add_argument("--to", default=".", help="Local folder to extract into (default: current folder)")

    p = sub.add_parser("attach", parents=[common], help="Live Kiro agent session in tmux (Kiro only; use ns run for Claude)")
    p.add_argument("--job", help="Open the agent in that job's workspace")
    p.add_argument("--new-session", action="store_true")

    p = sub.add_parser("stop", parents=[common], help="End the current session now")
    p.add_argument("--session", help="A specific session ID")
    p.add_argument("--all", action="store_true", help="End every session ns has recorded (see ns sessions)")

    p = sub.add_parser("sessions", parents=[common], help="List the sessions ns started and which are probably alive")
    p.add_argument("--json", action="store_true", help="Print a JSON array on stdout")

    p = sub.add_parser("eval", parents=[common], help="Measure the agent on fixture tasks (list, setup, run)")
    p.add_argument("action", choices=["list", "setup", "run"])
    p.add_argument("--repo", help="setup, run: owner/name of a repository you own that holds the fixture branches "
                   "(or set $NS_EVAL_REPO)")
    p.add_argument("--tasks", metavar="IDS", help="Comma list of task ids (t01 or the full id); default: all")
    p.add_argument("--dir", metavar="PATH", help="The evals folder (default: evals/ of the checkout you are in)")
    p.add_argument("--engine", choices=ENGINES, help="run: agent engine (default: $KR_ENGINE, else the saved one)")
    p.add_argument("--model", help="run: claude: sonnet, haiku or opus; kiro: a Kiro model id (default: auto)")
    p.add_argument("--max-usd-total", type=_positive_usd, default=10.0, metavar="N",
                   help="run: refuse when the worst case (sum of the task caps) is above N US dollars (default: 10)")
    p.add_argument("--yes", action="store_true", help="run: start the jobs (they spend real money); without it ns eval refuses")
    p.add_argument("--dry-run", action="store_true", help="run: check tasks, fixtures and budget; start nothing")
    p.add_argument("--parallel", type=_positive_int, default=4, metavar="N", help="run: jobs running at once (default: 4)")
    p.add_argument("--new-session", action="store_true", help="run: give each job its own microVM")
    p.add_argument("--out", metavar="FILE", help="run: where to write the results JSON (default: evals/results/RUN-ID.json)")

    p = sub.add_parser("pool", parents=[common], help="Keep warm sessions ready (start N, status, stop)")
    p.add_argument("action", choices=["start", "status", "stop"])
    p.add_argument("count", nargs="?", type=int, help="start: how many sessions to warm")

    p = sub.add_parser("sh", parents=[common], help="Run a raw shell command on the microVM (debugging)")
    p.add_argument("shell_command", metavar="COMMAND")

    p = sub.add_parser("doctor", parents=[common], help="Check the setup and say what to fix")
    p.add_argument("--quick", action="store_true", help="Skip the check that starts a session")

    p = sub.add_parser("onboard", parents=[common], help="Set up your own runtime (once per developer)")
    p.add_argument("--prefix", default="kr", help="Shared base prefix (default: kr)")
    p.add_argument("--name", help="Your short name (default: from your AWS identity)")
    p.add_argument("--memory", type=int, default=8192, choices=[1024, 2048, 4096, 8192],
                   help="Baseline MiB; sessions burst to 4x (default 8192: up to 8 vCPU / 32 GB)")
    p.add_argument("--idle-timeout", type=_idle_timeout, default=3600, metavar="SECONDS",
                   help=f"Seconds before an idle session ends ({IDLE_TIMEOUT_RANGE[0]}-{IDLE_TIMEOUT_RANGE[1]}, default 3600)")
    p.add_argument("--aws-access", choices=["none", "view"], default="none",
                   help="AWS permissions inside the session: none (default) or view (read-only list and describe)")
    p.add_argument("--monthly-budget", type=_budget, metavar="USD",
                   help="Turn on cost guardrails: a monthly budget in USD with email alerts (needs --budget-email)")
    p.add_argument("--budget-email", metavar="EMAIL", help="Where the budget and activity alerts are sent")
    p.add_argument("--bedrock-budget", type=_budget, metavar="USD",
                   help="Monthly budget in USD for ALL Bedrock and Claude spend in the account (not just yours); needs --budget-email")
    p.add_argument("--no-smoke-test", action="store_true", help="Skip the `ns doctor` health check after the deploy")
    p.add_argument("--yes", action="store_true", help="Don't ask before creating anything")
    p.add_argument("--takeover", action="store_true",
                   help="Use a name even though another login created it (for example after your login name changed)")

    sub.add_parser("keys", parents=[common], help="Replace your GitHub token (and the optional Kiro key)")
    p = sub.add_parser("upgrade", parents=[common], help="Move your runtime to the latest agent image")
    p.add_argument("--aws-access", choices=["none", "view"], default=None,
                   help="Change the AWS permissions inside the session (default: keep the current setting)")
    p.add_argument("--monthly-budget", type=_budget, metavar="USD",
                   help="Set the monthly budget in USD; 0 switches the cost guardrails off (default: keep)")
    p.add_argument("--budget-email", metavar="EMAIL", help="Change where the budget and activity alerts are sent")
    p.add_argument("--bedrock-budget", type=_budget, metavar="USD",
                   help="Set the account-wide monthly Bedrock budget in USD; 0 switches it off (default: keep)")
    p.add_argument("--image", metavar="TAG", default=None,
                   help="Move to a specific build, such as build-7 or git-1a2b3c4d5e6f-s0a1b2c3d, instead of the latest (roll back). latest is refused")
    p.add_argument("--no-wait", action="store_true",
                   help="Start the stack update and return at once; check progress with ns doctor")

    p = sub.add_parser("offboard", parents=[common], help="Delete your runtime and keys")
    p.add_argument("--delete-files", action="store_true", help="Also delete your files on the shared storage")
    p.add_argument("--yes", action="store_true", help="Don't ask for confirmation")

    admin = sub.add_parser("admin", help="Account setup, done once by a lead")
    admin_sub = admin.add_subparsers(dest="admin_command", required=True, metavar="<command>")
    p = admin_sub.add_parser("deploy-base", parents=[common], help="Create or update the shared base stack")
    p.add_argument("--prefix", default="kr")
    p = admin_sub.add_parser("build-image", parents=[common], help="Build and publish the agent image on CodeBuild")
    p.add_argument("--prefix", default="kr")
    p.add_argument("--source", help="Image source folder (default: kiro/ in this repository)")
    p.add_argument("--allow-dirty", action="store_true",
                   help="Build even though the image source has uncommitted changes")
    p.add_argument("--team-steering", metavar="DIR",
                   help="Folder of team steering *.md files to put in the image (saved in config.json; "
                        "KR_TEAM_STEERING overrides)")
    parser.commands = sub.choices  # name -> subparser, for ns completion
    return parser


def _completion_tables(parser: argparse.ArgumentParser) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Walk the argparse tree. Returns (words, values): words maps a command path ("run", "admin",
    "admin deploy-base"; "" is the top level) to the options and fixed words that complete there, and
    values maps "path --flag" to that flag's choices."""
    words: dict[str, list[str]] = {}
    values: dict[str, list[str]] = {}

    def walk(path: str, p: argparse.ArgumentParser) -> None:
        found = [o for o in p._option_string_actions if o.startswith("--")]
        for action in p._actions:
            choices = [str(c) for c in action.choices] if action.choices is not None else []
            if isinstance(action, argparse._SubParsersAction):
                for name, subparser in action.choices.items():
                    found.append(name)
                    walk(f"{path} {name}".strip(), subparser)
            elif action.option_strings:
                if choices:
                    for option in action.option_strings:
                        values[f"{path} {option}".strip()] = choices
            else:
                found += choices
        words[path] = sorted(set(found))

    walk("", parser)
    return words, values


def _role(args: argparse.Namespace) -> dict:
    """--role as a keyword argument, left out when not given."""
    return {"role": args.role} if args.role else {}


def _is_job_ref(ctx, text: str) -> bool:
    """True when `text` is one word that names a job started from this machine (its id or its last characters)."""
    word = text.strip()
    return bool(word) and " " not in word and any(job.id == word or job.id.endswith(word) for job in ctx.state.jobs)


def _engine(args: argparse.Namespace) -> dict:
    """--engine and --max-usd as keyword arguments, left out when not given."""
    options: dict = {"engine": args.engine} if args.engine else {}
    if getattr(args, "max_usd", None) is not None:
        options["max_usd"] = args.max_usd
    return options


def _wait_options(args: argparse.Namespace) -> dict:
    """--stop-when-done, --timeout and --allow-overlap as keyword arguments, left out when not given."""
    options: dict = {}
    if args.stop_when_done:
        options["stop_when_done"] = True
    if args.timeout is not None:
        options["timeout_minutes"] = args.timeout
    if getattr(args, "allow_overlap", False):
        options["allow_overlap"] = True
    if getattr(args, "wait", False):
        options["wait"] = True
        options["report"] = bool(args.report)
        options["tail"] = args.tail
    return options


_SESSION_COMMANDS = frozenset({"exec", "run", "logs", "status", "wait", "fan", "shard", "merge", "ship", "flow",
                               "attach", "resume"})


def _preload_sdk(command: str | None) -> None:
    """Import boto3 and the AgentCore SDK on a background thread for a command that talks to a session, so the
    import overlaps config and credential work. Safe: load_sdk holds one lock for the whole import chain, and
    every other import of those packages goes through load_sdk."""
    if command not in _SESSION_COMMANDS or os.environ.get("KR_NO_PRELOAD"):
        return

    def work() -> None:
        try:
            from .aws import load_sdk

            load_sdk(runtime=True)
        except Exception:  # noqa: BLE001, S110 - the command's own import reports it
            pass

    threading.Thread(target=work, name="kr-sdk", daemon=True).start()


def _dispatch(args: argparse.Namespace) -> int:
    _preload_sdk(getattr(args, "command", None))
    if getattr(args, "json", False):
        # stdout carries only the JSON. Progress normally goes to stdout on Windows (see
        # progress_stream), which would mix notes into the JSON there.
        os.environ["KR_PROGRESS"] = "stderr"

    if args.command in ("onboard", "keys", "upgrade", "offboard", "admin"):
        from . import provisioning as p

        return _dispatch_provisioning(args, p)
    if args.command == "doctor":
        from .doctor import run_doctor

        return run_doctor(args.quick, args.profile, args.region)
    return _dispatch_rest(args)


def _dispatch_provisioning(args: argparse.Namespace, p) -> int:
    if args.command == "onboard":
        return p.cmd_onboard(args.profile, args.region, args.prefix, args.name, args.memory, args.idle_timeout,
                             not args.no_smoke_test, args.takeover, args.aws_access,
                             args.monthly_budget, args.budget_email, args.bedrock_budget, args.yes)
    if args.command == "keys":
        return p.cmd_keys(args.profile, args.region)
    if args.command == "upgrade":
        return p.cmd_upgrade(args.profile, args.region, args.aws_access, args.monthly_budget, args.budget_email,
                             args.image, not args.no_wait, args.bedrock_budget)
    if args.command == "offboard":
        return p.cmd_offboard(args.profile, args.region, args.delete_files, args.yes)
    if args.command == "admin":
        if args.admin_command == "deploy-base":
            return p.admin_deploy_base(args.profile, args.region, args.prefix)
        return p.admin_build_image(args.profile, args.region, args.prefix, args.source, args.allow_dirty, args.team_steering)
    raise KrError(f"Unknown command: {args.command}")  # unreachable: the caller picked these five


def _dispatch_rest(args: argparse.Namespace) -> int:
    if args.command == "eval":
        from .evals import cmd_eval

        return cmd_eval(args)
    if args.command == "flow":
        from .flow import cmd_flow

        return cmd_flow(args.profile, args.region, args.manifest, args.repo, args.max_jobs, args.dry_run,
                        **({"resolve": True} if args.resolve else {}),
                        **{k: v for k, v in (("engine", args.engine), ("model", args.model),
                                             ("protect_tests", args.protect_tests)) if v})

    if args.command == "migrate":
        from .extras import cmd_migrate

        return cmd_migrate(args.apply)
    if args.command == "completion":
        from .extras import completion_script

        words, values = _completion_tables(_parser())
        # The script goes into a shell startup file: on Windows text mode would turn each LF into CRLF,
        # and bash then fails on every line ("$'\\r': command not found").
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(newline="\n")
        print(completion_script(args.shell, words, values), end="")
        return 0
    if args.command == "engine":
        if args.engine:
            print(f"Default engine saved: {args.engine} ({save_engine(args.engine)}). "
                  "$KR_ENGINE and --engine still override it.")
        else:
            engine, source = default_engine()
            print(f"{engine} ({source})")
        return 0
    if args.command == "fan" and args.report and not args.wait:
        raise KrError("--report only applies together with --wait.")
    if args.command == "fan" and args.timeout is not None:
        if not args.stop_when_done and not args.wait:
            raise KrError("--timeout only applies together with --stop-when-done.")
        if args.timeout <= 0:
            raise KrError("--timeout must be more than 0 minutes.")

    from . import commands as c

    ctx = c.Context(args.profile, args.region)
    if args.command in ("run", "fan"):
        from .extras import warn_local_changes

        warn_local_changes(args.repo)
    if args.command == "whoami":
        from .extras import cmd_whoami

        return cmd_whoami(ctx)
    if args.command == "cancel":
        from .extras import cmd_cancel

        return cmd_cancel(ctx, args.job)
    if args.command == "run":
        return c.cmd_run(ctx, args.prompt, args.repo, args.base, args.model, args.bg, args.new_session,
                         args.protect_tests, **_role(args), **_engine(args))
    if args.command == "fan":
        return c.cmd_fan(ctx, args.prompt_file, args.repo, args.base, args.model, args.new_session, args.max_jobs,
                         args.protect_tests, **_role(args), **_wait_options(args), **_engine(args))
    if args.command == "resume":
        if not 1 <= len(args.args) <= 2:
            raise KrError('Usage: ns resume [JOB] "PROMPT" (quote the prompt).')
        if len(args.args) == 1 and args.engine and _is_job_ref(ctx, args.args[0]):
            job, prompt = args.args[0], ""  # `ns resume JOB --engine OTHER`: a handoff needs no prompt
        else:
            job, prompt = (args.args if len(args.args) == 2 else [None, args.args[0]])
        return c.cmd_resume(ctx, job, prompt, args.model, args.bg, args.protect_tests, **_role(args),
                           **_engine(args))
    if args.command == "exec":
        return c.cmd_exec(ctx, args.shell_command, args.bg, args.full, args.fetch, args.new_session)
    if args.command == "shard":
        from .shard import cmd_shard

        words = args.shard_command
        return cmd_shard(ctx, args.jobs, words[0] if len(words) == 1 else shlex.join(words), args.full, args.weights,
                         args.write_weights, args.timeout, args.keep_sessions)
    if args.command == "merge":
        from .merge import cmd_merge

        return cmd_merge(ctx, args.branches, args.base, args.into, args.test, args.resolve, args.repo, args.new_session)
    if args.command == "ship":
        from .ship import cmd_ship

        return cmd_ship(ctx, args.branches, args.into, args.test, args.title, args.upstream, args.dry_run, args.new_session, args.no_test)
    if args.command == "logs":
        return c.cmd_logs(ctx, args.job, not args.no_follow)
    if args.command == "status":
        from .extras import cmd_status

        return cmd_status(ctx, args.running, args.failed, **({"as_json": True} if args.json else {}))
    if args.command == "wait":
        from .wait import cmd_wait

        return cmd_wait(ctx, args.jobs, args.timeout, args.any, args.all_running, report=args.report, tail=args.tail)
    if args.command == "office":
        return c.cmd_office(ctx, args.port, not args.no_browser, args.limit)
    if args.command == "fetch":
        return c.cmd_fetch(ctx, args.paths, args.job, args.to)
    if args.command == "attach":
        return c.cmd_attach(ctx, args.job, args.new_session)
    if args.command == "stop":
        return c.cmd_stop(ctx, args.session, args.all)
    if args.command == "sessions":
        from .sessions import cmd_sessions

        return cmd_sessions(ctx, **({"as_json": True} if args.json else {}))
    if args.command == "pool":
        from . import pool

        if args.action == "start":
            if args.count is None:
                raise KrError("Usage: ns pool start N")
            return pool.cmd_pool_start(ctx, args.count)
        if args.count is not None:
            raise KrError(f"ns pool {args.action} takes no number.")
        return pool.cmd_pool_status(ctx) if args.action == "status" else pool.cmd_pool_stop(ctx)
    return c.cmd_sh(ctx, args.shell_command)


def _aws_message(error: BaseException) -> str:
    """One line for an AWS error: the code once, then the service's message and a next step."""
    from botocore.exceptions import ClientError

    if not isinstance(error, ClientError):
        return f"AWS error: {error}"
    info = error.response.get("Error", {})
    code, message = info.get("Code", "AWS error"), info.get("Message") or str(error)
    hints = {"ResourceNotFoundException": "The runtime or resource was not found. Run `ns doctor`.",
             "ThrottlingException": "AWS is throttling requests. Wait a minute and retry.",
             "AccessDenied": "Your AWS role lacks permission for this operation.",
             "AccessDeniedException": "Your AWS role lacks permission for this operation."}
    return f"{code}: {message}" + (f" {hints[code]}" if code in hints else "")


def _saved_config_missing() -> bool:
    try:
        Config.load()
    except KrError:
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to a legacy code page; job output (progress bars, emoji) would crash print().
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # no-op for non-text streams
    parser = _parser()
    if not (sys.argv[1:] if argv is None else argv) and _saved_config_missing():
        print("First time? Run `ns onboard`.\n")
        parser.print_help()
        return 0
    args, extra = parser.parse_known_args(argv)
    if extra:
        # `ns resume JOB --bg "prompt"`: argparse stops collecting positionals at the first option.
        # A prompt that starts with "-" must follow `--`: `ns resume JOB --bg -- "- fix it"`.
        if args.command == "resume" and extra[0] == "--":
            args.args += extra[1:]
        elif args.command == "resume" and not any(item.startswith("-") for item in extra):
            args.args += extra
        else:
            parser.error(f"unrecognized arguments: {' '.join(extra)}")
    try:
        return _dispatch(args)
    except KrError as error:
        print(f"ns: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except EOFError:
        print("ns: this command needs to ask you something, but input is closed. Run it from a terminal"
              + (" or pass --yes." if getattr(args, "command", "") == "offboard" else "."), file=sys.stderr)
        return 2
    except BrokenPipeError:
        # The reader (`| head`) went away. Point stdout at devnull so exit doesn't flush into the dead pipe.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError, AttributeError):  # stdout closed, or has no file descriptor
            pass
        return 0
    except Exception as error:
        profile = getattr(args, "profile", None)
        if profile is None:
            try:
                profile = Config.load().profile
            except Exception:  # noqa: BLE001, S110 - only a hint; an unreadable config must not hide the real error
                pass
        hint = login_hint(error, profile)
        from botocore.exceptions import BotoCoreError, ClientError

        if hint is None and isinstance(error, (ClientError, BotoCoreError)):
            if os.environ.get("KR_DEBUG"):
                raise
            print(f"ns: {_aws_message(error)}", file=sys.stderr)
            return 2
        if hint is None:
            if os.environ.get("KR_DEBUG"):
                raise
            print(f"ns: unexpected error: {type(error).__name__}: {error} (set KR_DEBUG=1 for the traceback)",
                  file=sys.stderr)
            print("ns: if this looks like a bug, report it to the project's issue tracker "
                  "with the KR_DEBUG=1 output.", file=sys.stderr)
            return 2
        print(f"ns: {strip_urls(hint)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
