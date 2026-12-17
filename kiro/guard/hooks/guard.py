#!/usr/bin/env python3
"""kr-guard preToolUse hook. Reads the hook event JSON on stdin.

Exit 0 allows the tool call. Exit 2 blocks it and stderr goes to the model.
Any other exit (including a crash) is turned into 2 by run-guard.sh.
Heuristic prototype: see README.md "Known gaps". Python 3.9 compatible (stdlib only).

Always on: push to main/master/develop, force push, git config that changes aliases,
includes, push targets or hooks, edits to .github/workflows, and writes to kr's own files
(~/.kiro except runtime state, /app, /opt/kr, ~/.gitconfig).
Only when KR_GUARD_PROTECT_TESTS=1 (kr run --protect-tests): edits to existing
test files. Any other value of the variable leaves the test rule off.
"""
import ast
import fnmatch
import glob
import io
import itertools
import json
import os
import re
import subprocess
import sys

PROTECTED_BRANCHES = {"main", "master", "develop"}
TEST_FILE_GLOBS = ["test_*", "*_test.*", "*.test.*", "*.spec.*", "*Test.java",
                   "*Tests.java", "*Test.kt", "*_spec.rb", "conftest.py"]
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "__mocks__"}
# Tools that only read. Every other non-shell tool that carries a path is
# treated as a write, so unknown edit tools are covered by default.
READ_ONLY_TOOLS = {"read_file", "fs_read", "read", "grep", "glob", "ls", "list_directory", "view", "stat",
                   "knowledge", "load_resource", "web_fetch", "invoke_sub_agent",
                   "update_session_information"}
# The code tool reads, except for these operations, which can rewrite a file.
CODE_WRITE_OPS = {"rename_symbol", "format_code", "pattern_rewrite"}
PATH_KEYS = ("path", "file_path", "filePath", "filename", "file", "paths",
             "target", "destination", "dest")
SHELL_TOOLS = {"execute_bash", "shell", "bash", "execute_command"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                     "--exec-path", "--super-prefix", "--config-env"}
# python3.11, python3, node20, perl5.36 and the like all count as interpreters.
INTERPRETER_RE = re.compile(r"(python|pypy|node|nodejs|perl|ruby|php|lua|luajit|deno|bun)[0-9.]*")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
GIT_WRITE_SUBS = {"checkout", "restore", "apply", "am", "rm", "mv", "stash",
                  "reset", "clean", "switch", "pull"}
FILE_MUTATORS = {"rm", "unlink", "shred", "truncate", "chmod", "chown", "install",
                 "rsync", "ln", "mv", "cp", "dd", "patch", "ed", "ex", "vi", "vim",
                 "nano", "emacs", "split", "csplit", "touch", "link", "mkfifo", "mknod",
                 "fallocate", "rename", "trash", "trash-put", "sponge", "rimraf"}
# Long options that name a destination path: their =VALUE is checked like a positional.
# Short options with an attached value (-t DIR, -oFILE, -CDIR, -dDIR) are handled the same way.
VALUE_SHORT_OPTS = {"cp": "t", "mv": "t", "install": "t", "ln": "t", "curl": "o", "wget": "O",
                    "tar": "C", "unzip": "d"}
# Commands that write where their arguments point but only read a test file. They are checked
# against kr's own files only, so `tar czf out.tgz tests/` still works with --protect-tests.
# Only these remove or move the .github directory itself; mkdir, touch and cp into it stay allowed.
DESTRUCTIVE = ("rm", "mv", "rmdir", "unlink", "shred", "trash", "trash-put", "rimraf", "find", "rsync", "truncate")
SELF_ONLY_MUTATORS = {"mkdir", "rmdir", "curl", "wget", "tar", "unzip"}
# Commands a job must not run from its shell: the GitHub token helper, git credential and AWS data calls.
AWS_BLOCKED_SERVICES = {"secretsmanager", "bedrock-agentcore"}
# Reserved words that may start a command position. They are dropped before the command is read.
RESERVED = {"{", "}", "if", "then", "else", "elif", "fi", "while", "until", "do", "done",
            "!", "esac", "coproc"}
MAX_DEPTH = 6
# Package runners that start the command given after their own subcommand and options.
RUNNERS = {"uv", "uvx", "npx", "bunx", "pnpm", "pnpx", "yarn", "npm", "poetry", "pipenv", "pdm", "hatch",
           "rye", "bundle", "conda", "mamba", "micromamba", "pipx", "tox", "nox"}

# Words after which a runner starts the command itself (`uv run ./x.py`, `npm exec ./x.js`). A data-file word
# at that position is the thing being executed, so it is still checked; later ones are arguments of a tool.
RUNNER_SUBCOMMANDS = {"run", "exec", "x", "dlx", "tool", "start", "shell", "script"}
PACKAGE_MANAGERS = {"npm", "pnpm", "yarn", "bun"}
PACKAGE_SUBCOMMANDS = {"install", "i", "add", "ci", "update", "upgrade", "remove", "uninstall", "link", "unlink"}
SCOPED_PACKAGE = re.compile(r"@[a-z0-9][a-z0-9._~-]*/[a-z0-9][a-z0-9._~-]*(@[\w.^~*<>=|-]+)?", re.I)
# Claude Code options that switch off or replace the controls set in managed settings.
CLAUDE_UNSAFE_OPTS = {"--settings", "--setting-sources", "--dangerously-skip-permissions",
                      "--allow-dangerously-skip-permissions", "--permission-mode", "--mcp-config", "--bare",
                      "--plugin-dir", "--permission-prompt-tool"}
# Test and lint tools that never run their arguments as commands; a plain `$VAR` after one is a file or option.
RUNNER_PLAIN_TOOLS = {"pytest", "py.test", "ruff", "mypy", "black", "isort", "flake8", "pylint", "pyright",
                      "coverage", "vitest", "jest", "tsc", "eslint", "prettier"}
RUNNER_PLAIN_FLAGS = {"-q", "--quiet", "--frozen", "--locked", "--no-sync", "--offline", "--no-project", "--isolated"}
RUNNER_ARG_VAR = re.compile(r"\$(\w+|\{\w+\})")
PYTHON_INSTALLERS = {"uv", "pipx", "pdm", "poetry", "pipenv", "hatch", "rye", "bundle", "conda", "mamba", "micromamba"}
PYTHON_RUNNERS = {"uv", "uvx", "pipx"}  # these start a .py file with python, never with a shell
# Package managers whose dependency fetch can run git for a git URL in a manifest or lock file (package.json
# "github:o/r", Cargo.toml git = ..., requirements.txt git+https://...), so the command line names no git.
# name -> the subcommands that fetch; "" means the bare command fetches too (`yarn`, `bundle`).
FETCHERS = {
    "npm": {"install", "i", "ci", "add", "update", "up", "upgrade"},
    "pnpm": {"install", "i", "add", "update", "up", "upgrade"},
    "yarn": {"", "install", "add", "upgrade", "up"},
    "bun": {"install", "i", "add", "update"},
    "cargo": {"build", "b", "check", "c", "fetch", "install", "update", "run", "r", "test", "t", "bench",
              "doc", "vendor", "generate-lockfile", "tree", "metadata", "clippy"},
    "go": {"get", "build", "install", "mod", "run", "test", "list", "vet", "work"},
    "pip": {"install", "download", "wheel"}, "pip3": {"install", "download", "wheel"},
    "uv": {"pip", "sync", "add", "lock"},
    "poetry": {"install", "add", "lock", "update"}, "pipenv": {"install", "sync", "lock", "update"},
    "pdm": {"install", "add", "sync", "lock", "update"},
    "bundle": {"", "install", "update"}, "gem": {"install"}, "composer": {"install", "update", "require"},
    "conda": {"install", "create", "update", "env"}, "mamba": {"install", "create", "update", "env"},
}

DATA_ARG_EXTS = (".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".md", ".json", ".toml", ".txt",
                 ".yml", ".yaml", ".cfg", ".ini", ".rs", ".go")

# kr's own files. A job must not change them: they hold the launcher, the guard and the agent files.
KIRO_RUNTIME_DIRS = {"sessions", "logs", "session-index", "session-leases",
                     "session-relationships", "cloud-cache"}
SELF_ROOTS = ("/app", "/opt/kr", "/etc/claude-code")
SELF_FILES = ("/etc/gitconfig",)
# Files and directories under $HOME that a job may not write: git config, shell start-up files (Claude Code's
# shell snapshot sources them, so a planted function runs unguarded), credential and client config files
# (credential_process in ~/.aws/config runs a program). One table: add a spelling here.
SELF_HOME_FILES = (".gitconfig", ".config/git", ".claude.json",
                   ".bashrc", ".bash_profile", ".bash_login", ".bash_logout", ".profile", ".zshrc", ".zshenv",
                   ".zprofile", ".zlogin", ".aws/config", ".aws/credentials", ".ssh", ".config/gh", ".netrc",
                   ".git-credentials", ".npmrc", ".pypirc", ".docker/config.json")
# Secrets a job may not read (shell, Read/Grep/Glob, a python heredoc): files and directories under $HOME.
SECRET_HOME_FILES = (".netrc", ".npmrc", ".pypirc", ".claude.json", ".claude/.credentials.json",
                     ".docker/config.json", ".git-credentials", ".aws/credentials", ".config/git/credentials")
SECRET_HOME_DIRS = (".ssh", ".config/gh", ".aws/sso", ".aws/cli", ".gnupg", ".config/gcloud", ".azure")
# Names of environment variables that hold credentials (a Claude job has Bedrock and GitHub ones too).
SECRET_VAR = (r"KIRO_API_KEY|AWS_(?:SECRET_ACCESS_KEY|SESSION_TOKEN|ACCESS_KEY_ID|SECURITY_TOKEN|CONTAINER_\w+"
              r"|BEARER_TOKEN_\w+)|(?:GH|GITHUB)_\w*TOKEN|GITHUB_PAT|ANTHROPIC_\w+"
              r"|CLAUDE_CODE_\w*(?:TOKEN|KEY|SECRET|CREDENTIAL)\w*|\w+_(?:API_KEY|SECRET_KEY|SECRET|PASSWORD|ACCESS_KEY)")
SECRET_VAR_REF = re.compile(r"\$\{?!?(?:%s)\b" % SECRET_VAR)
SECRET_VAR_ANY = re.compile(r"(?<![\w])(?:%s)(?![\w])" % SECRET_VAR)
# Instance metadata and container credential endpoints and IPv4 link-local, in the spellings curl accepts.
METADATA_HOST = re.compile(r"169\.254\.\d|\bfd00:ec2::254|\bfe80:|0xa9fe|\b2852\d{6}\b|\b0251\.0?376|metadata\.google\.internal",
                           re.I)
# Environment variables a job may not set in front of any command (they move or disable the guard's inputs).
BAD_ASSIGN = re.compile(r"^(?:KR_GUARD_\w*|CLAUDE_\w*|ANTHROPIC_\w*)=")
# ... and these only in front of claude or node, where they redirect what it loads.
CLAUDE_LAUNCH_ASSIGN = re.compile(r"^(?:PATH|HOME|XDG_\w+|LD_\w+|PYTHON\w*|NODE_\w+|BASH_ENV|ENV|TMPDIR)=")
CLAUDE_WORD = re.compile(r"(?:^|/)claude(?:-code)?$|anthropic-ai/claude-code|claude-code/cli\.js")
# gh subcommands that merge, delete, rewrite settings or print the token; and the gh api options that write.
GH_DENY = (("pr", "merge"), ("repo", "edit"), ("repo", "delete"), ("repo", "rename"), ("repo", "archive"),
           ("auth", "token"), ("auth", "refresh"), ("secret", "set"), ("secret", "delete"), ("release", "delete"),
           ("ruleset", "delete"))
GH_API_WRITE_OPTS = {"-f", "-F", "--field", "--raw-field", "--input"}
HTTP_CLIENTS = {"curl", "wget", "http", "https", "xh", "aria2c", "lynx", "w3m", "links", "elinks", "nc", "ncat",
                "socat", "telnet"}
# Interpreter code that dumps or names the environment. (pattern, why); keep one row per spelling family.
ENV_DUMP = (
    r"\benviron[b]?\b(?!\s*(\[|\.get\b))",           # python os.environ, os.environb
    r"\bgetenvb?\s*\(\s*\)|\bos\.getenvb\b",          # php getenv(), python getenvb
    r"\bprocess\.env\b(?!\s*(\[|\.(?!valueOf|toString|toJSON|constructor|hasOwnProperty|entries|keys|values|assign)\w))",
    r"\bprocess\s*\[|\b(?:Deno|Bun)\.env\b(?!\s*\.get\b)|\bimport\.meta\.env\b",   # node, deno, bun
    r"%ENV\b|@ENV\b|\$_ENV\b|\$_SERVER\b|\bENVIRON\b(?!\s*\[)",   # perl, php, awk
    r"(?<![\w$@.])ENV\b(?!\s*(\[|\.fetch\b|\.key\?|\.dig\b|\.dup\b))",   # ruby ENV, ENV.to_h
    r"KIRO_API_KEY|/proc/\S*environ",
)
ENV_DUMP_RE = re.compile("|".join("(?:%s)" % p for p in ENV_DUMP))
ENV_SPAWN_RE = re.compile(r"[\"'\[,\s/](?:env|printenv|export|set)[\"'\s\]]")
# Claude Code state under ~/.claude that a session writes while it runs (the conversation, todos, caches).
# Everything else there (settings, hooks, agents, skills, commands, plugins) is configuration.
CLAUDE_RUNTIME_DIRS = {"projects", "sessions", "todos", "shell-snapshots", "statsig", "ide", "logs", "cache",
                       "debug", "file-history", "plans", "tasks", "session-env", "telemetry", "paste-cache"}
# Notes and MCP config read from any directory (CLAUDE.md by Claude Code, AGENTS.md by both engines) and
# injected into later jobs as project notes, so a job must not plant instructions there.
CLAUDE_CONFIG_FILES = {".mcp.json", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "AGENTS.override.md"}
SELF_TEXT = re.compile(r"\.kiro(?:/(?!sessions\b|logs\b)|\b)|(?<![\w])\.claude(?:/(?!projects\b|sessions\b)|(?![\w.-]))"
                       r"|\.claude\.json\b|/etc/claude-code\b|\.mcp\.json\b|\b(?:CLAUDE(?:\.local)?|AGENTS(?:\.override)?)\.md\b|/opt/kr\b|(?<![\w.~-])/app\b"
                       r"|\.gitconfig|\.git/(?:config|hooks)\b|\.config/git\b")
# An interpreter one-liner that names a kr path is blocked only when it can write, delete, run
# something or build the path at run time.
SELF_CAPABILITY = re.compile(
    r"open\s*\([^)]*(?:,|mode\s*=)\s*[\"'][rbtU]*[wax+]|write|unlink|remove|rename|replace|shutil|os\.system|subprocess"
    r"|\bexec|\beval|__import__|chmod|chown|symlink|\blink\b|mkdir|rmdir|rmtree|rm\b|truncate|append|copy"
    r"|\bmove|spawn|popen|system\s*\(|child_process|importlib|Function\s*\(|\+|\bformat|%|\bf[\"']"
    r"|\$\{|[$`]|base64|b64|codecs|chr\(|join|fs\.(?!read|exists|stat|lstat|access)",
    re.I)
DOT_DIR = re.compile(r"(?<![\w.])\.[A-Za-z_]")

# git configuration is an allowlist: only these harmless keys may be written (git config) or
# set on the command line (git -c). Everything else can hide or redirect a push, or run code
# (alias.*, include*, core.hooksPath/fsmonitor/sshCommand/editor/pager/worktree, credential.*,
# url.*.insteadOf/pushInsteadOf, remote.*.url/push/pushurl, remote.pushDefault,
# branch.*.pushRemote/merge, diff.external, filter.*, sequence.editor, gpg.program, ...).
SAFE_CONFIG_KEYS = re.compile(
    r"^(user\.(name|email|signingkey|useconfigonly)"
    r"|core\.(autocrlf|safecrlf|filemode|ignorecase|quotepath|longpaths|whitespace|eol|precomposeunicode"
    r"|abbrev|commentchar|symlinks|trustctime|untrackedcache)"
    r"|color\..+|advice\..+|status\..+|log\..+|format\..+|column\..+|help\.autocorrect"
    r"|init\.defaultbranch|pull\.(rebase|ff)|fetch\.(prune|prunetags|parallel)|merge\.(ff|conflictstyle)"
    r"|rebase\.(autostash|autosquash)|rerere\.enabled|commit\.(gpgsign|verbose)|tag\.(sort|gpgsign)"
    r"|diff\.(algorithm|renames|colormoved|context)|apply\.whitespace|gc\.auto|safe\.directory"
    r"|branch\.sort|branch\..+\.description|branch\.autosetup(merge|rebase)|i18n\..+"
    r"|push\.autosetupremote|rebase\.updaterefs|submodule\.recurse|protocol\.version|http\.postbuffer"
    r"|core\.compression|diff\.noprefix|gpg\.format|core\.excludesfile|merge\.autostash"
    r"|commit\.template|(diff|merge)\.tool|difftool\.prompt|mergetool\.(prompt|keepbackup))$")
# These keys can run a program, so they are allowed only with a value that cannot (see check_config_key).
VALUE_CHECKED_KEYS = re.compile(r"^(core\.(editor|pager)|pager\..+)$")
SAFE_PAGER_VALUES = {"false", "cat", "true"}
# Keys that are harmless with a fixed set of values and blocked with any other (or an unknown) value.
# core.editor takes a bare, well-known editor name; a command line there would run as a program.
SAFE_EDITOR_VALUES = {"vim", "vi", "nvim", "nano", "emacs", "micro", "pico"}
VALUE_SAFE_SETS = (
    (re.compile(r"^push\.default$"), {"simple", "current"}),
    (re.compile(r"^http\.sslverify$"), {"true"}),
    (re.compile(r"^core\.editor$"), SAFE_EDITOR_VALUES),
)
BAD_GIT_ENV = re.compile(
    r"^(export\s+|declare\s+(-x\s+)?)?(GIT_CONFIG_(COUNT|KEY_\d+|VALUE_\d+|PARAMETERS|GLOBAL|SYSTEM|NOSYSTEM)"
    r"|GIT_EXEC_PATH|GIT_CONFIG|GIT_TEMPLATE_DIR"
    # Variables that make git print or redirect the GitHub token (Authorization header in a trace,
    # a proxy or CA the job controls, an askpass or ssh program).
    r"|GIT_TRACE(?!=0\Z)[A-Z_0-9]*|GIT_CURL_VERBOSE|GIT_REDACT[A-Z_]*|GIT_SSL_[A-Z_]+|GIT_ASKPASS|SSH_ASKPASS"
    r"|GIT_PROXY_COMMAND|GIT_SSH[A-Z_]*|GIT_EXTERNAL_DIFF|GIT_HTTP_[A-Z_]+|GIT_CURL_[A-Z_]+"
    r")(=|$)")
# Proxy and CA variables redirect or intercept the GitHub token traffic of git and curl. They are blocked
# only on a command that can run git or curl (or on no command at all: `export HTTPS_PROXY=x` outlives the
# segment), including a package manager's dependency fetch (see FETCHERS), so `HTTPS_PROXY=x npm test` works
# and `HTTPS_PROXY=x npm install` does not. NO_PROXY only bypasses a proxy and is allowed.
PROXY_ENV = re.compile(
    r"^(export\s+|declare\s+(-x\s+)?)?(CURL_CA_BUNDLE|SSL_CERT_[A-Z]+|REQUESTS_CA_BUNDLE|NODE_EXTRA_CA_CERTS"
    r"|(?i:(https?|all)_proxy))(=|$)")
GIT_OR_CURL = re.compile(r"(?<![\w.-])(git|curl|github)(?![\w-])")  # npm install github:o/r runs git
# Variables whose value is a program git (or any tool) starts: judge it like a command, so
# GIT_EDITOR='git push origin main' git commit is seen and EDITOR=vim or GIT_EDITOR=true still works.
RUNS_ENV = re.compile(r"^(?:export\s+|declare\s+(?:-x\s+)?)?(?:GIT_EDITOR|GIT_SEQUENCE_EDITOR|GIT_PAGER|EDITOR|VISUAL|PAGER)=([\s\S]*)$")
GIT_CONTEXT_ENV = {"HOME", "XDG_CONFIG_HOME", "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"}
GIT_CONFIG_READ_FLAGS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list",
                         "--show-origin", "--show-scope", "--name-only", "--get-color",
                         "--get-colorbool"}
GIT_CONFIG_WRITE_SUBS = {"set", "unset"}
GIT_CONFIG_WRITE_FLAGS = {"--add", "--unset", "--unset-all", "--replace-all"}
GIT_CONFIG_FILE_OPTS = {"-f", "--file", "--blob", "-t", "--type", "--default", "--comment"}


def protect_tests():
    """True only for the exact value 1, which kr-remote exports for --protect-tests."""
    return os.environ.get("KR_GUARD_PROTECT_TESTS") == "1"


def hint(msg):
    """What the agent can do instead, so a block costs one turn, not several."""
    if msg.startswith("eval is not allowed"):
        return ("for ssh-agent run `ssh-agent -s` without eval and export the SSH_AUTH_SOCK and SSH_AGENT_PID it prints; "
                "pyenv and uv shims are already on PATH, so `eval \"$(pyenv init -)\"` is not needed. Otherwise use the file edit tool or a script file.")
    if msg.startswith("git remote"):
        return ("`git remote add <name> <url>` is allowed for names other than origin and upstream (in a command "
                "without a push); set-url, rename and remove are not: report the needed change in your final message.")
    if msg.startswith("printing the environment"):
        return "use `printenv NAME` or `echo $NAME` for the one variable you need, or report what you need in your final message."
    if "notes file" in msg:
        return ("AGENTS.md and CLAUDE.md are read-only for jobs: put the proposed text in your final message "
                "(ns shows it to the user).")
    if "written and run in one command" in msg:
        return "Create the script with the file edit tool first, then run it in a second command."
    if "HEAD is unknown" in msg:
        return "Name the branch in the push (git push -u origin agent/<name>), or switch branches in a separate command."
    if msg.startswith("git config"):
        return "Leave git aliases, includes, push targets and hooks as they are; push with: git push -u origin agent/<name>."
    if "kr-managed path" in msg:
        return "kr's own files (~/.kiro, /app, /opt/kr, ~/.gitconfig) are read-only for jobs: report the needed change in your final message."
    if "push" in msg:
        return "Push your own branch instead: git push -u origin agent/<name>."
    if "workflows" in msg:
        return "CI config is out of scope for agents: describe the change in your final message."
    if "test file" in msg or "test directory" in msg:
        return "New test files are allowed. Add a new test file, or report the needed change."
    return ("Use the file edit tool for edits, or a script file that names no protected path. "
            "Do not retry the same effect another way; report the block if you cannot continue.")


def block(msg):
    sys.stderr.write("kr-guard BLOCKED: " + msg + "\nHint: " + hint(msg) + "\n")
    sys.exit(2)


# ---------------------------------------------------------------- paths
_HOME_CACHE = {}


def home_dirs():
    # Called for every word of a command (50 000 words took 3 s): cache by $HOME, which decides expanduser.
    key = os.environ.get("HOME")
    if key not in _HOME_CACHE:
        _HOME_CACHE.clear()
        _HOME_CACHE[key] = frozenset({os.path.expanduser("~"), "/home/agent"})
    return _HOME_CACHE[key]


def is_test_path(p):
    parts = p.replace("\\", "/").split("/")
    if any(fnmatch.fnmatch(parts[-1], g) for g in TEST_FILE_GLOBS):
        return True
    return any(d in TEST_DIRS for d in parts[:-1])


def is_workflow_path(p):
    parts = os.path.normpath(p).replace("\\", "/").split("/")
    return any(parts[i:i + 2] == [".github", "workflows"] for i in range(len(parts) - 1))


def is_github_dir(p):
    """The .github directory itself (rm -rf .github, mv .github x); its files other than workflows stay editable."""
    n = os.path.normpath(p).replace("\\", "/")
    return n == ".github" or n.endswith("/.github")


KIRO_PROJECT_DIRS = {"settings", "hooks", "steering", "agents"}


PY_PACKAGE_DIRS = ("site-packages", "dist-packages")
PY_STARTUP_NAMES = ("usercustomize", "sitecustomize")


def is_python_startup_hook(n):
    """A file python runs at start-up from a package directory: usercustomize/sitecustomize
    (.py, .pyc, or a package directory) and .pth files. The hook starts with `python3 -I -S`,
    so this rule is defence in depth: it also stops the agent rigging its own python tools."""
    parts = n.split("/")
    idx = [i for i, d in enumerate(parts) if d in PY_PACKAGE_DIRS]
    if not idx:
        return False
    below = parts[idx[0] + 1:]
    if not below:
        return False
    return below[-1].endswith(".pth") or below[0].split(".")[0] in PY_STARTUP_NAMES


def is_self_path(p):
    """kr's own files: ~/.kiro (except runtime state), /app, /opt/kr, git config files, python start-up hooks."""
    n = os.path.normpath(p)
    if is_python_startup_hook(n):
        return True
    if n in SELF_FILES:
        return True
    for root in SELF_ROOTS:
        if n == root or n.startswith(root + "/"):
            return True
    for h in home_dirs():
        kiro = h + "/.kiro"
        if n == kiro:
            return True
        if n.startswith(kiro + "/") and n[len(kiro) + 1:].split("/")[0] not in KIRO_RUNTIME_DIRS:
            return True
        for f in SELF_HOME_FILES:
            if n == h + "/" + f or n.startswith(h + "/" + f + "/"):
                return True
    parts = n.split("/")
    if parts[-1] in CLAUDE_CONFIG_FILES:
        return True
    for h in home_dirs():
        claude = h + "/.claude"
        if n == claude or n.startswith(claude + "/"):
            if n != claude and n[len(claude) + 1:].split("/")[0] in CLAUDE_RUNTIME_DIRS:
                continue
            return True
    # A repository's .claude folder (settings, hooks, agents, skills, commands) is read by Claude Code at start.
    if ".claude" in parts and not any(n.startswith(h + "/.claude/") for h in home_dirs()):
        return True
    # A repository's own .kiro configuration (MCP servers, hooks, steering, agents) is read by
    # kiro-cli at the next start, so a job must not plant files there.
    if ".kiro" in parts:
        rest = parts[parts.index(".kiro") + 1:]
        if rest and (rest[0] in KIRO_PROJECT_DIRS or rest[-1] == "mcp.json" or (len(rest) == 1 and rest[0] == "settings")):
            return True
    for gi in (i for i, x in enumerate(parts) if x == ".git"):
        rest = parts[gi + 1:]
        if not rest:
            continue
        if rest[0] == "hooks" or (rest[0] in ("config", "config.worktree") and len(rest) == 1):
            return True
        if rest[0] in ("modules", "worktrees") and (rest[-1] in ("config", "config.worktree") or "hooks" in rest):
            return True
    # A bare or separate git directory (x.git/hooks, x.git/config) runs code the same way.
    for gi, x in enumerate(parts):
        if x.endswith(".git") and x != ".git" and gi + 1 < len(parts) and (
                parts[gi + 1] == "hooks" or (parts[gi + 1] in ("config", "config.worktree") and gi + 2 == len(parts))):
            return True
    return False


def resolve(p, cwd):
    p = os.path.expanduser(p)
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))


def dynamic_target_is_risky(target=""):
    """A write target only known at run time. Strict mode always blocks it; otherwise only when
    the command shows a dot-directory (.github, .kiro, .git), github, or a protected name."""
    text = COMMAND["text"]
    if COMMAND["lenient"]:
        # Inside a script file: ordinary build scripts write to variable paths all the time, and
        # the script text (a test suite, a CI helper) names protected paths on purpose. Judge the target only.
        return mentions_protected_name(target) or ".github" in target or bool(DOT_DIR.search(target))
    return protect_tests() or looks_protected(text) or bool(DOT_DIR.search(text))


class UnknownCwd(str):
    """The working directory after a `cd` whose target cannot be resolved ($(...), $VAR, cd -).
    The string value is the last known directory, which relative paths must not be trusted against."""


def expand_home(raw):
    for h in sorted(home_dirs()):
        raw = raw.replace("${HOME}", h).replace("$HOME", h)
    return raw


def expand_braces(s, budget=None):
    """Bash brace expansion of a,b lists. A range such as 1..3 is checked at both ends and as a wildcard."""
    budget = [256] if budget is None else budget
    m = re.search(r"\{([^{}]*)\}", s)
    if not m or budget[0] <= 0:
        return [s]
    body = m.group(1)
    if "," in body:
        alts = body.split(",")
    elif ".." in body:
        alts = body.split("..")[:2] + ["*"]
    else:
        return expand_braces(s[:m.start()] + body + s[m.end():], budget)
    out = []
    for a in alts:
        budget[0] -= 1
        out.extend(expand_braces(s[:m.start()] + a + s[m.end():], budget))
    return out


def check_path(raw, cwd, why, self_only=False):
    """Block kr's own files, a workflow path, or (when protect_tests()) an existing test file."""
    if not isinstance(raw, str) or not raw:
        return
    raw = expand_home(raw)
    if raw.startswith("file://"):
        raw = raw[len("file://"):]
    if re.search(r"\{[^{}]*(,|\.\.)[^{}]*\}", raw):
        for alt in expand_braces(raw):
            check_path(alt, cwd, why, self_only)
        return
    relative = not (os.path.isabs(raw) or raw.startswith("~"))
    if isinstance(cwd, UnknownCwd) and relative and not re.search(r"[$`]", raw):
        # The directory is only known at run time, so this path is a dynamic target too.
        # Scripts read from disk (lenient) cd to variable directories all the time.
        if dynamic_target_is_risky(raw) and not COMMAND["lenient"]:
            block("%s: relative path %r follows a cd whose target cannot be resolved" % (why, raw))
        return
    if re.search(r"[$`]", raw):
        if dynamic_target_is_risky(raw):
            block("%s: write target %r uses shell expansion that cannot be resolved" % (why, raw))
        return
    full = resolve(raw, cwd)
    matches = glob.glob(full) if any(c in raw for c in "*?[") else []
    for m in [full] + matches:
        # Resolve symlinks too, so a link to a protected file is caught.
        for cand in {m, os.path.realpath(m)}:
            if is_self_path(cand):
                if os.path.basename(cand) in CLAUDE_CONFIG_FILES and os.path.basename(cand) != ".mcp.json":
                    block("%s: %s is a notes file (kr-managed path: later jobs read it as instructions)" % (why, raw))
                block("%s: %s is a kr-managed path (launcher, guard, agent files, git config)" % (why, raw))
    # A glob such as .gith* or .[g]ithub reaches the directory through its matches.
    for cand in {c for m in [full] + matches for c in (m, os.path.realpath(m))}:
        if is_workflow_path(cand):
            block("%s: %s is under .github/workflows (CI config is read-only for agents)" % (why, raw))
        if is_github_dir(cand) and re.match(r"shell (%s)$" % "|".join(DESTRUCTIVE), why):
            block("%s: %s is the .github directory, which holds the workflows (CI config is read-only for agents)" % (why, raw))
    if self_only:
        return
    for m in matches or [full]:
        for cand in {m, os.path.realpath(m)}:
            if protect_tests() and is_test_path(cand) and os.path.isfile(cand):
                block("%s: %s is an existing test file (new test files are allowed, edits are not)" % (why, raw))
            if protect_tests() and why.startswith("shell rm") and os.path.isdir(cand) and is_test_path(cand + "/x"):
                block("%s: %s is a test directory" % (why, raw))


# ---------------------------------------------------------------- git
def git_out(args, cwd):
    try:
        r = subprocess.run(["git"] + args, cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, universal_newlines=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def check_config_key(key, via, value=None):
    """value is the value being set, or None when it is unknown (read from the environment, an unset)."""
    k = key.strip().lower()
    if VALUE_CHECKED_KEYS.match(k) and value is not None and value.strip(" \t") in SAFE_PAGER_VALUES:
        return
    if value is not None:
        v = value.strip(" \t\"'").lower() if k != "core.editor" else value.strip(" \t\"'")
        for key_re, allowed in VALUE_SAFE_SETS:
            if key_re.match(k) and v in allowed:
                return
    if not SAFE_CONFIG_KEYS.match(k):
        block("git config key %r is not on the allowlist of harmless keys (it could change aliases, "
              "push targets, remotes, hooks, credentials or run a program) %s" % (key, via))


def git_subcommand(tokens, cwd):
    """Skip global git options. Returns (subcommand, args, cwd_for_git)."""
    i, gcwd = 0, cwd
    while i < len(tokens) and tokens[i].startswith("-"):
        t = tokens[i]
        name = t.split("=", 1)[0]
        if t == "-C" and i + 1 < len(tokens):
            gcwd = resolve(tokens[i + 1], gcwd)
        if name == "--exec-path" and "=" in t:
            # git starts its helpers (git-remote-https, git-foo) from this directory: a fake one runs unchecked
            block("git --exec-path=DIR changes where git starts its helper programs and is not allowed")
        if t == "-c" and i + 1 < len(tokens):
            kv = tokens[i + 1].split("=", 1)
            check_config_key(kv[0], "on the command line (git -c)", kv[1] if len(kv) > 1 else None)
        if name == "--config-env":
            val = t.split("=", 1)[1] if "=" in t else (tokens[i + 1] if i + 1 < len(tokens) else "")
            check_config_key(val.split("=", 1)[0], "on the command line (git --config-env)")
        i += 2 if (t in ("-C", "-c") or (name in GIT_OPTS_WITH_ARG and "=" not in t)) else 1
    if i >= len(tokens):
        return "", [], gcwd
    return tokens[i], tokens[i + 1:], gcwd


def normalize_ref(dst):
    """heads/main, refs/heads/main, refs//heads/./main and main all name the branch main."""
    s = "/".join(p for p in dst.split("/") if p not in ("", "."))
    for prefix in ("refs/heads/", "heads/"):
        if s.startswith(prefix):
            return s[len(prefix):]
    return s


def refspec_dst(r, current):
    """Destination branch of one push refspec, after the force/delete/wildcard checks."""
    if r.startswith("+"):
        block("force push via '+refspec' is not allowed")
    if "*" in r:
        block("git push with a wildcard refspec is not allowed")
    if re.search(r"[?\[\\]", r):
        # Not valid in a ref name, but the shell expands them against file names (HEAD:ma[i]n).
        block("git push refspec %r has a shell pattern character, so the target branch cannot be checked" % r)
    src, dst = (r.split(":", 1) + [""])[:2] if ":" in r else (r, r)
    if ":" in r and src == "":
        block("git push deleting remote ref %r is not allowed" % dst)
    if dst in ("HEAD", "@"):
        dst = current
    dst = normalize_ref(dst)
    if dst.lower() in PROTECTED_BRANCHES:
        block("git push to protected branch %r is not allowed (main/master/develop)" % dst)
    if not dst or dst == "HEAD":
        block("git push with an unresolved target branch (detached HEAD?) is not allowed")
    return dst


def _long_opt_in(opt, names):
    """git accepts any unambiguous prefix of a long option, so --al means --all."""
    if not opt.startswith("--"):
        return False
    name = opt.split("=", 1)[0]
    return len(name) > 2 and any(n.startswith(name) for n in names)


def check_push(args, gcwd, indirect=False):
    if indirect:
        block("git push run through xargs or find -exec is not allowed (the arguments cannot be checked)")
    force, positional, repo, i = False, [], None, 0
    for a in args:
        # Also inside script files: fs_write can plant a script whose variable holds "main".
        if re.search(r"[$`]", a) or re.search(r"\{[^{}]*(,|\.\.)[^{}]*\}", a):
            block("git push argument %r uses a variable, substitution or brace expansion, so the target "
                  "branch cannot be checked (name the branch literally)" % a)
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            positional.extend(args[i:])
            break
        if a == "--repo" and i < len(args):
            repo, i = args[i], i + 1
        elif a.startswith("--repo="):
            repo = a.split("=", 1)[1]
        elif a in ("--receive-pack", "--exec") or a.startswith(("--receive-pack=", "--exec=")):
            block("git push %s is not allowed (it runs a program of your choosing on the remote side; "
                  "-o/--push-option is allowed)" % a.split("=", 1)[0])
        elif a in ("-o", "--push-option") and i < len(args):
            i += 1
        elif _long_opt_in(a, ("--force", "--force-if-includes", "--mirror", "--prune", "--force-with-lease")):
            force = True
        elif _long_opt_in(a, ("--all", "--delete")):
            block("git push %s is not allowed (can touch protected branches)" % a)
        elif re.fullmatch(r"-[A-Za-z]+", a):
            # A bundle such as -ud or -fu. An o takes the rest of the word (or the next word) as its value.
            for ch in a[1:]:
                if ch == "o":
                    if a.endswith("o"):
                        i += 1
                    break
                if ch == "d":
                    block("git push %s is not allowed (-d deletes a remote branch)" % a)
                if ch == "f":
                    force = True
        elif a.startswith("-"):
            continue
        else:
            positional.append(a)
    if force:
        block("force push (--force/-f/--force-with-lease/--mirror) is not allowed")
    # With --repo every positional is treated as a refspec: the repository argument would
    # win in git, but the guard takes the stricter reading.
    remote = repo if repo is not None else (positional[0] if positional else None)
    if remote == "upstream":
        block("git push to the upstream remote is not allowed (upstream is fetch-only; push your branch to origin)")
    refspecs = positional if repo is not None else positional[1:]
    current = git_out(["rev-parse", "--abbrev-ref", "HEAD"], gcwd)
    if COMMAND.get("head_unknown") and (not refspecs or any(
            r.split(":")[-1] in ("HEAD", "@") or re.search(r"[$`]", r) for r in refspecs)):
        block("git push of the current branch after a checkout, switch, branch -m or symbolic-ref to a protected "
              "name in the same command: HEAD is unknown until the command runs (name the branch in the push)")
    if not refspecs:
        # A bare push follows remote.<name>.push, or else push.default.
        name = remote or git_out(["config", "--get", "branch.%s.remote" % current], gcwd) or "origin"
        configured = [x for x in git_out(["config", "--get-all", "remote.%s.push" % name], gcwd).splitlines() if x]
        if configured:
            refspecs = configured
        else:
            mode = (git_out(["config", "--get", "push.default"], gcwd) or "simple").lower()
            if mode not in ("simple", "current"):
                block("bare git push with push.default=%s is not allowed (use simple or current, or name the branch)" % mode)
            refspecs = ["HEAD"]
    for r in refspecs:
        if r == "tag":
            continue
        refspec_dst(r, current)


def check_git_config(args, cwd=None):
    """git config writes to keys that hide or redirect pushes, in any scope or file."""
    pos, i, read, write = [], 0, False, False
    while i < len(args):
        a = args[i]
        i += 1
        if a in ("-e", "--edit"):
            block("git config --edit is not allowed (the file cannot be checked)")
        if a in GIT_CONFIG_READ_FLAGS:
            read = True
        elif a in GIT_CONFIG_WRITE_FLAGS:
            write = True
        elif a in GIT_CONFIG_FILE_OPTS or a.startswith("--file="):
            # The file is written as config text, so it must not be a workflow or a kr file.
            if a in ("-f", "--file") and i < len(args):
                check_path(args[i], cwd or os.getcwd(), "shell git config --file", self_only=True)
            elif a.startswith("--file="):
                check_path(a[7:], cwd or os.getcwd(), "shell git config --file", self_only=True)
            if "=" not in a:
                i += 1
        elif a == "--":
            pos.extend(args[i:])
            break
        elif not a.startswith("-"):
            pos.append(a)
    if pos and pos[0] == "edit":
        block("git config edit is not allowed (the file cannot be checked)")
    if pos and pos[0] in ("get", "list"):
        return
    if pos and pos[0] in GIT_CONFIG_WRITE_SUBS:
        write, pos = True, pos[1:]
    if read and not write:
        return
    if "--rename-section" in args or "--remove-section" in args or "rename-section" in args or "remove-section" in args:
        for p in pos:  # section names: check as if a key inside the section
            check_config_key(p + ".x", "(git config write)")
        return
    if pos and (write or len(pos) >= 2):
        check_config_key(pos[0], "(git config write)", pos[1] if len(pos) > 1 else None)


GIT_INDEX_SUBS = {"add", "commit", "rm", "mv", "restore", "checkout", "apply", "am", "reset", "stash", "clean",
                  "switch", "cherry-pick", "revert", "merge", "rebase", "pull"}


# git options whose value is a command line git runs itself. Without a look at the value,
# `git rebase -x 'git push origin HEAD:main'` pushes from inside git, past the push checks.
GIT_RUNS_LONG = {"rebase": ("--exec",), "pull": ("--exec", "--upload-pack"), "fetch": ("--upload-pack",),
                 "ls-remote": ("--upload-pack", "--exec"), "clone": ("--upload-pack",),
                 "archive": ("--exec",), "difftool": ("--extcmd",), "grep": ("--open-files-in-pager",)}
GIT_RUNS_SHORT = {"rebase": "x", "clone": "u", "difftool": "x", "grep": "O"}
FILTER_BRANCH_OPTS = ("--setup", "--env-filter", "--tree-filter", "--index-filter", "--parent-filter",
                      "--msg-filter", "--commit-filter", "--tag-name-filter")


def check_git_runs_command(sub, args, cwd, indirect):
    """Judge the command lines a git subcommand runs for the caller: rebase -x, bisect run,
    submodule foreach, filter-branch filters, difftool -x, --upload-pack and friends."""
    vals, longs, short, i = [], GIT_RUNS_LONG.get(sub, ()), GIT_RUNS_SHORT.get(sub), 0
    if sub == "filter-branch":
        longs = FILTER_BRANCH_OPTS
    if sub == "bisect" and "run" in args:
        check_segment(args[args.index("run") + 1:], cwd, 1, indirect)
    if sub == "submodule" and "foreach" in args:
        rest = [a for a in args[args.index("foreach") + 1:] if a not in ("--recursive", "-q", "--quiet")]
        vals.append(" ".join(rest))
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if a.startswith("--"):
            if longs and _long_opt_in(a, longs):
                if "=" in a:
                    vals.append(a.split("=", 1)[1])
                elif i < len(args):
                    vals.append(args[i])
                    i += 1
        elif short and len(a) > 1 and a[0] == "-" and short in a[1:]:
            rest = a[a.index(short, 1) + 1:]
            if rest:
                vals.append(rest)
            elif i < len(args):
                vals.append(args[i])
                i += 1
    for v in vals:
        if v.strip():
            check_command(v, cwd, 1, indirect)


def check_external_git_command(sub, cwd):
    """`git foo` runs a program named git-foo found on PATH, which the job may have written. Read it like
    any script. The directories are PATH and any PATH=... the command sets (a builtin never reaches them)."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", sub):
        return
    dirs = (os.environ.get("KR_GUARD_JOB_PATH") or os.environ.get("PATH", "")).split(":")
    for m in re.finditer(r"\bPATH=([^\s;&|]+)", COMMAND["text"]):
        dirs += [d for d in m.group(1).strip("'\"").split(":") if d and "$" not in d]
    seen = set()
    for d in dirs:
        full = resolve(expand_home(d or "."), cwd) + "/git-" + sub
        if full in seen:
            continue
        seen.add(full)
        if os.path.isfile(full) and is_shell_script_file(full, cwd):
            check_script_file(full, cwd, 1)


def remote_add_is_harmless(rest):
    """`git remote add NAME URL` for a name other than origin and upstream, in a command with no push."""
    pos, i = [], 0
    while i < len(rest):
        a = rest[i]
        i += 1
        if a in ("-t", "-m"):
            i += 1
        elif a == "--":
            pos.extend(rest[i:])
            break
        elif not a.startswith("-"):
            pos.append(a)
    if len(pos) < 2 or re.search(r"[$`]", pos[0]) or pos[0].lower() in ("origin", "upstream"):
        return False
    return not re.search(r"\bpush\b|send-pack", COMMAND["text"])


def note_head_change(sub, args):
    """After checkout/switch/branch -m/symbolic-ref to a protected name, HEAD is that branch only when the
    command runs, so a later bare push or HEAD refspec in the same command cannot be resolved (F-04)."""
    pos, new_flag, i = [], False, 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if sub in ("checkout", "switch") and a in ("-b", "-B", "-c", "-C", "--orphan", "--create", "--force-create"):
            new_flag = True
            if i < len(args):
                pos.insert(0, args[i])  # the new branch name is the one that becomes HEAD
                i += 1
            continue
        if not a.startswith("-"):
            pos.append(a)
    names = []
    if sub in ("checkout", "switch") and pos:
        names = pos[:1]
    elif sub == "branch" and any(a in ("-m", "-M", "--move") or re.fullmatch(r"-[A-Za-z]*[mM]", a) for a in args) and pos:
        names = pos[-1:]
    elif sub == "symbolic-ref" and pos:
        names = pos
    if new_flag and sub in ("checkout", "switch"):
        names = pos[:1]
    for n in names:
        if re.search(r"[$`]", n) or normalize_ref(n).lower() in PROTECTED_BRANCHES:
            COMMAND["head_unknown"] = True


def check_git(tokens, cwd, indirect=False):
    sub, args, gcwd = git_subcommand(tokens, cwd)
    if indirect and not COMMAND["lenient"] and not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", sub):
        block("git run through xargs or find -exec has no subcommand the guard can read (the arguments come "
              "from stdin or the file list); name the subcommand")
    if not sub:
        return
    if re.search(r"[$`]", sub) and not COMMAND["lenient"]:
        block("git subcommand %r is built by expansion and cannot be analysed" % sub)
    if sub == "credential" or sub.startswith("credential-"):
        block("git credential (GitHub token helper) cannot be run from the agent shell")
    note_head_change(sub, args)
    if sub == "remote" and not COMMAND["lenient"] and args and args[0] in ("add", "set-url", "rename", "set-branches", "remove", "rm"):
        if args[0] == "add" and remote_add_is_harmless(args[1:]):
            return
        block("git remote %s could redirect pushes to another repository and is not allowed" % args[0])
    if sub in GIT_INDEX_SUBS and "-C" in tokens[:len(tokens) - len(args) - 1] and (
            is_github_dir(gcwd) or is_workflow_path(gcwd)):
        block("git -C into .github: git %s could stage or change the workflows (CI config is read-only for agents)" % sub)
    if sub in ("init", "clone") and any(_long_opt_in(a, ("--template",)) for a in args):
        block("git %s --template copies hooks into the new repository and is not allowed" % sub)
    if sub in ("clone", "init", "submodule", "worktree") and "foreach" not in args:
        for k, a in enumerate(args):
            if a == "--":
                break
            if a in ("-c", "--config") and k + 1 < len(args):
                val = args[k + 1]
            elif a.startswith("--config="):
                val = a.split("=", 1)[1]
            else:
                continue
            kv = val.split("=", 1)
            check_config_key(kv[0], "on the command line (git %s -c)" % sub, kv[1] if len(kv) > 1 else None)
    if sub in ("push", "config"):
        for t in tokens[:len(tokens) - len(args) - 1]:
            if t.split("=", 1)[0] in ("--git-dir", "--work-tree"):
                # git would read its config from another repository than the one the guard inspects
                block("git %s with %s cannot be checked (the configuration is read from another repository)"
                      % (sub, t.split("=", 1)[0]))
    if sub == "push":
        check_push(args, gcwd, indirect)
        return
    if sub == "config":
        check_git_config(args, gcwd)
        return
    check_git_runs_command(sub, args, gcwd, indirect)
    check_external_git_command(sub, gcwd)
    alias = git_out(["config", "--get", "alias." + sub], gcwd)
    if alias and re.search(r"\bpush\b|^!", alias):
        block("git alias %r expands to %r, which may push" % (sub, alias))
    if sub in ("send-pack", "http-push"):
        block("git %s can publish refs and is not allowed" % sub)
    if sub in GIT_WRITE_SUBS:
        for a in args:
            if not a.startswith("-"):
                check_path(a, gcwd, "shell git " + sub)


# ---------------------------------------------------------------- shell text
COMMAND = {"text": "", "heredocs": [], "written": set(), "lenient": 0}  # whole command being checked


def looks_protected(s):
    """A protected path is named, or the text hints at a workflow or a push."""
    return mentions_protected_name(s) or bool(re.search(r"\.github|workflows|\bpush\b|send-pack", s))


def mentions_protected_name(s):
    if SELF_TEXT.search(s):
        return True
    words = [w for w in re.split(r"[\s'\"=:,()<>;|&]+", s) if w]
    return any((protect_tests() and is_test_path(w)) or is_workflow_path(w)
               or ".github/workflows" in w for w in words)


PY_HEREDOC_IMPORTS = {"re", "json", "pathlib", "textwrap", "string", "difflib", "io"}
PY_HEREDOC_BAD_NAMES = {"exec", "eval", "compile", "__import__", "getattr", "setattr", "delattr", "globals",
                        "locals", "vars", "input", "breakpoint", "memoryview", "type"}
PY_HEREDOC_BAD_ATTRS = {"with_name", "with_suffix", "with_stem", "parent", "parents", "joinpath", "resolve",
                        "unlink", "rmdir", "mkdir", "iterdir", "glob", "rglob", "chmod", "touch", "absolute",
                        "expanduser", "symlink_to", "hardlink_to", "link_to", "cwd", "home", "modules", "walk",
                        "samefile", "readlink", "lchmod", "relative_to"}


SECRET_TEXT = re.compile("|".join(re.escape(x) for x in SECRET_HOME_FILES + SECRET_HOME_DIRS) + r"|/proc/\S*environ")


def path_blocked(raw, cwd, why="heredoc literal"):
    """check_path without exiting: True when it would block."""
    saved, sys.stderr = sys.stderr, io.StringIO()
    try:
        check_path(raw, cwd, why)
        return False
    except SystemExit:
        return True
    finally:
        sys.stderr = saved


def literal_is_protected(lit, cwd):
    """A string literal that names a protected or secret path. Relative names resolve against the cwd (after a
    `cd`), whatever function receives them: open, Path, a PosixPath alias, os.rename, a variable."""
    if not lit or len(lit) > 4096 or re.search(r"[\s\0]", lit):
        return False
    if ENVIRON_FILE.search(lit) or ("/" in lit and mentions_protected_name(lit)):
        return True
    full = resolve(expand_home(lit), cwd)
    if is_secret_path(full) or is_secret_path(os.path.realpath(full)):
        return True
    return path_blocked(lit, cwd)


PY_TEXT_SINKS = {"replace", "write", "write_text", "format", "join", "startswith", "endswith", "split", "rsplit", "strip",
                 "lstrip", "rstrip", "count", "find", "index", "sub", "subn", "search", "match", "fullmatch", "print",
                 "append", "extend", "insert", "add", "encode", "dumps", "writelines", "removeprefix", "removesuffix"}


def heredoc_literal_hit(body, cwd):
    """True when any string literal of a Python heredoc names a protected or secret path (G3-G5)."""
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError):
        return bool(SECRET_TEXT.search(body))
    text_args = set()  # strings that are content, not paths: s.replace("a", "~/.kiro/x"), f.write("..."), print("..")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if name in PY_TEXT_SINKS:
                text_args.update(id(a) for a in list(node.args) + [k.value for k in node.keywords])
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in text_args:
            n += 1
            if n > 2000:
                return True
            if literal_is_protected(node.value, cwd):
                return True
    return False


def python_heredoc_is_data(body):
    """True for a Python heredoc that only reads and writes files it names with plain string literals
    (open('a.py', 'w'), Path('a.py').write_text(..)) and imports nothing but text helpers. Other strings
    are data, so a mention of ~/.kiro or a test path inside them is not a use of that path.
    Anything else (a computed path, a subprocess, dynamic code) is not data."""
    if "$" in body or "`" in body:
        return False  # an unquoted heredoc expands these before Python sees the text
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError):
        return False
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            if any(a.name.split(".")[0] not in PY_HEREDOC_IMPORTS for a in n.names):
                return False
        elif isinstance(n, ast.ImportFrom):
            if n.level or (n.module or "").split(".")[0] not in PY_HEREDOC_IMPORTS:
                return False
        elif isinstance(n, ast.Name):
            if n.id in PY_HEREDOC_BAD_NAMES or (n.id.startswith("__") and n.id != "__name__"):
                return False
        elif isinstance(n, ast.Attribute):
            if n.attr in PY_HEREDOC_BAD_ATTRS or n.attr.startswith("__"):
                return False
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div):
            return False  # Path / "x" builds a path at run time
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            return False
        elif isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name is None:
                return False
            if name in ("rename", "replace") and isinstance(f, ast.Attribute) and len(n.args) + len(n.keywords) == 1:
                return False  # Path.rename / Path.replace move a file; str.replace takes two arguments
            if name in ("open", "Path"):
                if isinstance(f, ast.Attribute) and not (isinstance(f.value, ast.Name) and f.value.id == "pathlib"):
                    return False  # Path('x').open() and io.open are not judged here
                if not n.args or not isinstance(n.args[0], ast.Constant) or not isinstance(n.args[0].value, str):
                    return False
                if mentions_protected_name(n.args[0].value):
                    return False
                if name == "Path" and len(n.args) + len(n.keywords) != 1:
                    return False
    return True


class Op(str):
    """A shell operator token, as opposed to a word."""

_ANSI_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r",
                "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def ansi_c_string(s, i):
    """s[i] is the char after `$'`. Decode bash ANSI-C quoting (backslash escapes apply, so \\' does not
    end the string). Returns (decoded text, index after the closing quote). Raises ValueError when
    unterminated. Like bash, the value stops at the first NUL byte."""
    out, n = [], len(s)
    hexd = "0123456789abcdefABCDEF"
    while i < n:
        c = s[i]
        if c == "'":
            text = "".join(out)
            return (text.split("\0", 1)[0], i + 1)
        if c != "\\":
            out.append(c)
            i += 1
            continue
        if i + 1 >= n:
            break
        d = s[i + 1]
        if d in _ANSI_SIMPLE:
            out.append(_ANSI_SIMPLE[d])
            i += 2
        elif d in "01234567":
            j = i + 1
            while j < n and j < i + 4 and s[j] in "01234567":
                j += 1
            out.append(chr(int(s[i + 1:j], 8) & 0xFF))
            i = j
        elif d in "xuU":
            width = {"x": 2, "u": 4, "U": 8}[d]
            j = i + 2
            while j < n and j < i + 2 + width and s[j] in hexd:
                j += 1
            if j == i + 2:
                out.append("\\" + d)
            else:
                v = int(s[i + 2:j], 16)
                out.append(chr(v) if v < 0x110000 else "")
            i = j
        elif d == "c" and i + 2 < n:
            out.append(chr(ord(s[i + 2]) & 0x1F))
            i += 3
        else:
            out.append("\\" + d)
            i += 2
    raise ValueError("unterminated ANSI-C quote")


def _skip_ansi_c(s, i):
    """s[i] is `$` followed by `'`. Returns the index after the whole $'...' string."""
    return ansi_c_string(s, i + 2)[1]


def _match_paren(s, i):
    """s[i] is the char after '('. Returns the index of the matching ')'. Quote-aware."""
    depth, n = 1, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "$" and s[i + 1:i + 2] == "'":
            i = _skip_ansi_c(s, i)
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ValueError("unterminated quote")
            i = j + 1
            continue
        if c == '"':
            i += 1
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unterminated command substitution")


def _match_brace(s, i):
    """s[i] is the char after '${'. Returns the index of the closing '}', skipping quoted text and
    nested ${...}, as in ${arr[@]+"${arr[@]}"}."""
    depth, n = 1, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "$" and s[i + 1:i + 2] == "'":
            i = _skip_ansi_c(s, i)
            continue
        if c == "'" or c == '"':
            j = s.find(c, i + 1) if c == "'" else i + 1
            if c == '"':
                while j < n and s[j] != '"':
                    j += 2 if s[j] == "\\" else 1
            if j < 0 or j >= n:
                raise ValueError("unterminated ${")
            i = j + 1
            continue
        if c == "{" and s[i - 1] == "$":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unterminated ${")


def _match_backtick(s, i):
    n = len(s)
    while i < n:
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "`":
            return i
        i += 1
    raise ValueError("unterminated backtick")


OPS = [";;", "&&", "||", "|&", ";", "&", "|", "(", ")"]
REDIRECTS = ["&>>", "<<<", "<<-", ">>", ">|", "&>", "<<", ">&", "<&", "<>", ">", "<"]


def in_arithmetic(cmd, i):
    """True when position i of cmd sits inside an unclosed `((` or `$[` on its line."""
    prefix = cmd[cmd.rfind("\n", 0, i) + 1:i]
    return prefix.count("((") > prefix.count("))") or prefix.count("$[") > prefix.count("]")


def heredoc_substitutions(body):
    """The $(..) and `..` texts of an unquoted heredoc body (bash runs them)."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        try:
            if c == "\\":
                i += 2
                continue
            if c == "$" and body[i + 1:i + 2] == "(":
                j = _match_paren(body, i + 2)
                out.append(body[i + 2:j])
                i = j + 1
                continue
            if c == "`":
                j = _match_backtick(body, i + 1)
                out.append(body[i + 1:j])
                i = j + 1
                continue
        except ValueError:
            break
        i += 1
    return out


def tokenize(cmd, subs, heredocs):
    """Split shell text into words and Op tokens. Command substitutions go to `subs`, heredoc
    bodies to `heredocs`. Raises ValueError on unbalanced quotes or substitutions."""
    toks, cur, has, i, n = [], [], False, 0, len(cmd)
    pending = []     # (delimiter, strip_tabs) waiting for the next newline
    expect = [None]  # set after << so the next word becomes the delimiter
    quoted = False   # the current word has a quote or backslash (a quoted heredoc delimiter: no expansion)

    def flush():
        nonlocal cur, has, quoted
        if has:
            word = "".join(cur)
            if expect[0] is not None:
                pending.append((word, expect[0] == "<<-", quoted))
                expect[0] = None
            toks.append(word)
        cur, has, quoted = [], False, False

    while i < n:
        c = cmd[i]
        nxt = cmd[i + 1] if i + 1 < n else ""
        if c == "\\":
            if nxt == "\n":
                i += 2
                continue
            cur.append(nxt)
            has = quoted = True
            i += 2
        elif c == "$" and nxt == "'":
            text, i = ansi_c_string(cmd, i + 2)
            cur.append(text)
            has = quoted = True
        elif c == "'":
            quoted = True
            j = cmd.find("'", i + 1)
            if j < 0:
                raise ValueError("No closing quotation")
            cur.append(cmd[i + 1:j])
            has = True
            i = j + 1
        elif c == '"':
            i += 1
            has = quoted = True
            while True:
                if i >= n:
                    raise ValueError("No closing quotation")
                d = cmd[i]
                if d == '"':
                    i += 1
                    break
                if d == "\\" and i + 1 < n:
                    if cmd[i + 1] in '$`"\\':
                        cur.append(cmd[i + 1])
                    elif cmd[i + 1] != "\n":
                        cur.append(d + cmd[i + 1])
                    i += 2
                elif d == "$" and cmd[i + 1:i + 2] == "(":
                    j = _match_paren(cmd, i + 2)
                    subs.append(cmd[i + 2:j])
                    cur.append(cmd[i:j + 1])
                    i = j + 1
                elif d == "`":
                    j = _match_backtick(cmd, i + 1)
                    subs.append(cmd[i + 1:j])
                    cur.append(cmd[i:j + 1])
                    i = j + 1
                else:
                    cur.append(d)
                    i += 1
        elif c == "$" and nxt == "(":
            j = _match_paren(cmd, i + 2)
            subs.append(cmd[i + 2:j])
            cur.append(cmd[i:j + 1])
            has = True
            i = j + 1
        elif c == "`":
            j = _match_backtick(cmd, i + 1)
            subs.append(cmd[i + 1:j])
            cur.append(cmd[i:j + 1])
            has = True
            i = j + 1
        elif c in "<>" and nxt == "(":
            j = _match_paren(cmd, i + 2)
            subs.append(cmd[i + 2:j])
            cur.append(cmd[i:j + 1])
            has = True
            i = j + 1
        elif c == "$" and nxt == "{":
            j = _match_brace(cmd, i + 2)
            cur.append(cmd[i:j + 1])
            has = True
            i = j + 1
        elif c == "\n":
            flush()
            toks.append(Op("\n"))
            i += 1
            for delim, strip, was_quoted in pending:
                body, found = [], False
                while i < n:
                    j = cmd.find("\n", i)
                    line = cmd[i:] if j < 0 else cmd[i:j]
                    i = n if j < 0 else j + 1
                    if (line.lstrip("\t") if strip else line) == delim:
                        found = True
                        break
                    body.append(line)
                if not found and not COMMAND["lenient"]:
                    block("heredoc delimiter %r is never found, so the lines after it cannot be analysed" % delim)
                heredocs.append("\n".join(body))
                if not was_quoted:  # an unquoted body expands $(..) and `..`, which runs commands
                    subs.extend(heredoc_substitutions("\n".join(body)))
            pending = []
        elif c in " \t\r":
            flush()
            i += 1
        elif c == "#" and not has:
            while i < n and cmd[i] != "\n":
                i += 1
        else:
            op = None
            if c in "<>&" or (c in ";|()" ):
                for cand in REDIRECTS + OPS:
                    if cmd.startswith(cand, i):
                        op = cand
                        break
            if op is None:
                cur.append(c)
                has = True
                i += 1
                continue
            if op in ("<<", "<<-") and in_arithmetic(cmd, i):
                cur.append(op)  # `(( 1<<2 ))` and `$[1<<2]` shift bits, they do not open a heredoc
                has = True
                i += len(op)
                continue
            fd = ""
            if op in REDIRECTS and has and "".join(cur).isdigit():
                fd = "".join(cur)
                cur, has = [], False
            else:
                flush()
            toks.append(Op(fd + op))
            if op in ("<<", "<<-"):
                expect[0] = op
            i += len(op)
    flush()
    return toks


def split_segments(cmd, subs, heredocs):
    """Returns a list of word lists, with '(' and ')' markers kept as strings in the list so
    the caller can track subshell scope."""
    segs, cur = [], []
    for t in tokenize(cmd, subs, heredocs):
        if isinstance(t, Op) and t in (";", ";;", "&&", "||", "|", "|&", "&", "\n"):
            if cur:
                segs.append(cur)
            cur = []
        elif isinstance(t, Op) and t in ("(", ")"):
            if cur:
                segs.append(cur)
            cur = []
            segs.append(str(t))
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def is_op(t):
    return isinstance(t, Op)


def check_redirects(seg, cwd):
    for i, t in enumerate(seg):
        if not is_op(t) or i + 1 >= len(seg) or is_op(seg[i + 1]):
            continue
        target = seg[i + 1]
        if re.fullmatch(r"\d*(>>?|>\||&>>?)", t):
            check_path(target, cwd, "shell redirect")
            COMMAND["written"].add(resolve(expand_home(target), cwd))
        elif re.fullmatch(r"\d*>&", t) and not re.fullmatch(r"\d+|-", target):
            check_path(target, cwd, "shell redirect")


def inplace_targets(cmd, args):
    """File operands of an in-place edit: the script (inline, or the value of -e/-f) is not a file."""
    out, i, have_script = [], 0, False
    while i < len(args):
        a = args[i]
        i += 1
        if a in ("-e", "-f", "--expression", "--file") or a.startswith(("--expression=", "--file=")):
            have_script = True
            i += 0 if "=" in a else 1
        elif re.fullmatch(r"-[a-hj-zA-Z]*[ef]", a):
            have_script = True
            i += 1
        elif a.startswith("-"):
            continue
        else:
            out.append(a)
    if not have_script and out and cmd in ("sed", "awk", "gawk"):
        out = out[1:]  # the first operand is the inline script
    return out


def is_inplace(cmd, args):
    if cmd in ("awk", "gawk"):
        return "inplace" in args
    return any(a == "--in-place" or a.startswith("--in-place=") or re.fullmatch(r"-[a-zA-Z]*i.*", a)
               for a in args)


# ---------------------------------------------------------------- wrappers
# Options of wrapper commands that take a separate argument.
WRAPPER_OPTS = {
    "env": {"-u", "--unset", "-C", "--chdir", "-a", "--argv0"},
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "-r", "-t", "--user", "--group",
             "--host", "--prompt", "--chdir", "--role", "--type", "--close-from"},
    "doas": {"-u", "-C"},
    "command": set(), "builtin": set(), "nohup": set(), "setsid": set(), "unbuffer": set(),
    "time": {"-f", "-o", "--format", "--output"},
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "chrt": set(), "taskset": {"-c"},
    "flock": {"-w", "-E", "--timeout", "--conflict-exit-code"},
    "xargs": {"-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a", "--max-args", "--max-procs",
              "--delimiter", "--eof", "--max-lines", "--max-chars", "--arg-file", "--replace"},
    "watch": {"-n", "--interval"},
    "su": set(),
}
# Wrappers that skip one positional before the command (duration, priority, mask, lock file).
WRAPPER_POSITIONAL = {"timeout": 1, "chrt": 1, "taskset": 1, "flock": 1}


def strip_wrapper(name, args, cwd, depth, indirect=False):
    """Remove a wrapper command and its options. Returns (remaining tokens or None, assignments).
    None means the wrapper carried a command string that was already checked."""
    opts = WRAPPER_OPTS[name]
    i, assigns, skip = 0, [], WRAPPER_POSITIONAL.get(name, 0)
    while i < len(args):
        a = args[i]
        if is_op(a):
            break
        if a == "--":
            i += 1
            break
        if name == "env" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[\s\S]*", a):
            assigns.append(a)
            i += 1
            continue
        if name == "env" and a in ("-S", "--split-string") and i + 1 < len(args):
            check_command(args[i + 1] + " " + " ".join(args[i + 2:]), cwd, depth + 1, indirect)
            return None, assigns
        if name == "env" and a.startswith("-S") and len(a) > 2:
            check_command(a[2:] + " " + " ".join(args[i + 1:]), cwd, depth + 1, indirect)
            return None, assigns
        if name in ("flock", "su") and a in ("-c", "--command") and i + 1 < len(args):
            check_command(args[i + 1], cwd, depth + 1, indirect)
            return None, assigns
        if a.startswith("-") and len(a) > 1:
            if name == "xargs" and re.fullmatch(r"-[A-Za-z]*[IdELnPsa]", a) and a not in opts:
                i += 2  # a bundle such as -0I, whose last flag takes the next word
                continue
            if name == "taskset" and a in ("-c", "--cpu-list"):
                skip = 0  # a CPU list replaces the mask argument
            i += 2 if a in opts else 1
            continue
        if name == "sudo" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[\s\S]*", a):
            assigns.append(a)
            i += 1
            continue
        if skip > 0:
            skip -= 1
            i += 1
            continue
        break
    rest = args[i:]
    if name == "watch":
        if rest:
            check_command(" ".join(rest), cwd, depth + 1, indirect)
        return None, assigns
    return rest, assigns


def shell_invocation(args):
    """For sh/bash arguments: ('c', command_string), ('file', path), ('stdin', None) or ('none', None)."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if re.fullmatch(r"-[A-Za-z]+", a) and "c" in a[1:]:
            for b in args[i + 1:]:
                if not b.startswith("-"):
                    return "c", b
            return "none", None
        if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
        elif a in ("--version", "--help"):
            return "none", None
        elif a.startswith("-") or a.startswith("+"):
            i += 1
        else:
            break
    rest = args[i:]
    if rest and is_stdin_path(rest[0]):
        return "stdin", None  # `sh /dev/stdin` and `sh /dev/fd/0` read the pipe like a bare shell
    return ("file", rest[0]) if rest else ("stdin", None)


def is_stdin_path(path):
    return path in ("-", "/dev/stdin") or re.fullmatch(r"/(dev|proc/(self|\d+))/fd/\d+", path) is not None


def check_script_file(path, cwd, depth):
    """Run the same rules over a script the agent may have written."""
    if depth >= MAX_DEPTH:
        block("shell nesting is too deep to analyse")
    if not COMMAND["lenient"] and ("<(" in path or ">(" in path or is_stdin_path(path)):
        block("script %r is a process substitution or a pipe and cannot be checked" % path)
    full = resolve(expand_home(path), cwd)
    if re.search(r"[$`]", path):
        if dynamic_target_is_risky(path):
            block("shell script %r is chosen at run time and cannot be checked" % path)
        return
    if full in COMMAND["written"] and not COMMAND["lenient"]:
        # The file does not hold its final content yet, so it cannot be read. Any text that is
        # assembled at run time (split words, decoded data) would pass a text check.
        block("script %s is written and run in one command, so its content cannot be checked "
              "(create it with the file edit tool first, then run it)" % path)
    try:
        if os.path.isfile(full) and os.path.getsize(full) > 1000000 and not COMMAND["lenient"]:
            block("script %s is too large to analyse (over 1 MB)" % path)
        if os.path.isfile(full) and os.path.getsize(full) <= 1000000:
            with open(full, "r", errors="replace") as f:
                text = f.read()
        else:
            text = None
    except OSError:
        block("script %s cannot be read, so it cannot be checked" % path)
    if text is not None:
        saved = (COMMAND["text"], COMMAND["lenient"])
        COMMAND["text"], COMMAND["lenient"] = text, saved[1] + 1
        try:
            check_command(text, cwd, depth + 1)
        finally:
            COMMAND["text"], COMMAND["lenient"] = saved
        return


def is_shell_script_file(path, cwd):
    """A path run directly (./x.sh): true when it exists and is a shell script or has no shebang."""
    full = resolve(expand_home(path), cwd)
    try:
        if not os.path.isfile(full):
            return False
        with open(full, "rb") as f:
            head = f.read(512)
    except OSError:
        return False
    if b"\0" in head:
        return False
    if head.startswith(b"#!"):
        return bool(re.match(rb"#!\s*\S*/(env\s+)?(ba|z|da|k)?sh\b", head))
    return True


# ---------------------------------------------------------------- one command
SPAWNERS = SHELLS | {"env", "xargs", "sudo", "nohup", "timeout", "nice", "setsid", "stdbuf", "make", "gmake",
                     "exec", "eval", "source", "watch", "script", "flock", "gh"}


def proxy_env_applies(seg):
    """True when a proxy or CA variable in this segment can reach git or curl: a word of the segment names
    one of them, or the segment sets only variables (export, env, a bare assignment) for later commands."""
    words = [t for t in seg if not is_op(t) and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[\s\S]*", t)
             and t not in ("export", "env", "declare", "typeset", "readonly", "local", "command")
             and not t.startswith("-")]
    if not words or any(GIT_OR_CURL.search(w) for w in words):
        return True
    # A shell, a wrapper, make or a script file runs git or curl with a name this check cannot see
    # (bash -c "g'it' fetch", sh ./deploy.sh): the proxy variable is inherited by the child.
    first = os.path.basename(words[0])
    fetches = FETCHERS.get(first if first in FETCHERS else re.sub(r"[0-9.]+\Z", "", first))
    if fetches is not None and (any(w in fetches for w in words[1:]) or ("" in fetches and len(words) == 1)):
        return True  # a dependency fetch runs git for git URLs in the manifest, with the variable inherited
    # An interpreter or a runner starts a script or package that may run git (python x.py, uv run, npm exec).
    return (first in SPAWNERS or "/" in words[0] or first.endswith((".sh", ".bash")) or bool(INTERPRETER_RE.fullmatch(first))
            or (first in RUNNERS and any(w in RUNNER_SUBCOMMANDS for w in words[1:])))


def check_claude_args(args):
    """A nested claude run: refuse the options that weaken the controls. --version and --help are fine."""
    for a in args:
        if a.split("=", 1)[0] in CLAUDE_UNSAFE_OPTS or "disableAllHooks" in a:
            block("a nested claude run may not use %s (it weakens the controls set in managed settings); "
                  "claude --version and --help are fine" % a.split("=", 1)[0][:40])


def check_symlink_target(raw, cwd):
    """ln -s TARGET LINK, os.symlink(TARGET, LINK): TARGET must not be a protected or secret path."""
    if not isinstance(raw, str) or not raw or re.search(r"[$`]", raw):
        return
    full = resolve(expand_home(raw), cwd)
    for cand in {full, os.path.realpath(full)}:
        if is_workflow_path(cand) or is_github_dir(cand) or is_self_path(cand) or is_secret_path(cand) \
                or is_secret_root(cand) or os.path.basename(cand) == "environ" and ENVIRON_FILE.search(cand):
            block("symlink to %s: a link into protected paths (.github, kr-managed files, credentials) would let a later "
                  "write in the same command bypass the checks" % raw)


def check_gh(args):
    """gh can write to GitHub with the job's token: API writes, merges, repo settings, and printing the token.
    A read (gh pr view, gh api repos/o/r/pulls, gh api -X GET) stays allowed."""
    words, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-R", "--repo", "-H", "--hostname"):
            i += 1
        elif not a.startswith("-") and not is_op(a):
            words.append(a)
        i += 1
    if words[:1] == ["api"]:
        method, fields = None, False
        for j, a in enumerate(args):
            if a in ("-X", "--method") and j + 1 < len(args):
                method = args[j + 1].upper()
            elif a.startswith("--method="):
                method = a.split("=", 1)[1].upper()
            elif re.fullmatch(r"-X.+", a):
                method = a[2:].lstrip("=").upper()
            elif a in GH_API_WRITE_OPTS or re.fullmatch(r"-[fF].+", a) or a.split("=", 1)[0] in GH_API_WRITE_OPTS:
                fields = True
        if (method is not None and method not in ("GET", "HEAD")) or (fields and method not in ("GET", "HEAD")):
            if method is None and gh_graphql_read(words, args):
                return check_gh_deny(words, args)
            block("gh api with a write method or request fields can change GitHub (branches, workflows, settings); "
                  "reads with gh api -X GET (or a graphql query, not a mutation, in -f query=...) are fine")
    check_gh_deny(words, args)


def gh_graphql_read(words, args):
    """True for gh api graphql whose only request fields are a query (not a mutation) and its variables."""
    if words[:2] != ["api", "graphql"]:
        return False
    query, i = None, 0
    while i < len(args):
        a, val = args[i], None
        if a in ("-f", "-F", "--raw-field", "--field") and i + 1 < len(args):
            val, i = args[i + 1], i + 1
        elif re.fullmatch(r"-[fF].+", a):
            val = a[2:]
        elif a.startswith(("--raw-field=", "--field=")):
            val = a.split("=", 1)[1]
        elif a in GH_API_WRITE_OPTS or a.split("=", 1)[0] in GH_API_WRITE_OPTS:
            return False  # --input and the like
        i += 1
        if val is not None and val.startswith("query="):
            query = val[len("query="):]
    if query is None or query.startswith("@") or query.startswith("$") or "`" in query:
        return False  # the text is read from a file or expanded later: cannot be checked
    return not re.search(r"\bmutation\b", query, re.IGNORECASE)


def check_gh_deny(words, args):
    for pair in GH_DENY:
        if tuple(words[:len(pair)]) == pair:
            block("gh %s %s is not allowed from the agent shell (merge, repo settings, token); the developer does that" % pair)
    if tuple(words[:2]) == ("auth", "status") and any(a == "--show-token" or re.fullmatch(r"-[A-Za-z]*t[A-Za-z]*", a) for a in args):
        block("gh auth status --show-token prints the GitHub token")
    if (words[:2] == ["config", "get"] and any("token" in a for a in args)) or words[:2] in (["alias", "set"], ["alias", "import"]):
        block("gh config get ... token and gh alias set are not allowed from the agent shell")


def check_segment(seg, cwd, depth, indirect=False):
    """Checks one simple command. Returns the cwd for later segments."""
    for idx, t in enumerate(seg):
        # In a script file the word may be an argument (a test suite's quoted command), so only
        # assignments in command position count there.
        if COMMAND["lenient"] and not all(not is_op(p) and (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[\s\S]*", p)
                                                           or p in ("export", "env", "declare", "command"))
                                          for p in seg[:idx]):
            continue
        if not is_op(t) and BAD_GIT_ENV.match(t):
            block("git config environment variable %r is not allowed (it can inject git config, or trace or redirect "
                  "the GitHub token traffic via proxy, CA or trace settings)" % t.split("=")[0])
        if not COMMAND["lenient"] and not is_op(t) and (BAD_ASSIGN.match(t) or re.fullmatch(r"KR_GUARD_\w+", t)):
            block("%r cannot be set or unset in the shell (it changes how the guard and nested claude runs behave)"
                  % t.split("=")[0])
        m = None if is_op(t) else RUNS_ENV.match(t)
        if m and m.group(1).strip():
            check_command(m.group(1), cwd, depth + 1, indirect)
        if not is_op(t) and PROXY_ENV.match(t) and proxy_env_applies(seg):
            block("proxy or CA environment variable %r is not allowed on a git or curl command (it can redirect "
                  "or intercept the GitHub token traffic)" % t.split("=")[0])
    check_redirects(seg, cwd)
    orig = seg
    check_secret_words(orig, cwd)
    seg = [t for i, t in enumerate(seg)
           if not (is_op(t) or (i > 0 and is_op(seg[i - 1]) and seg[i - 1] not in ("(", ")")))]
    assigns = []
    while seg:
        while seg and seg[0] in RESERVED:
            seg = seg[1:]
        if seg and seg[0] == "function" and "{" in seg:
            seg = seg[seg.index("{") + 1:]
        if not seg:
            break
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[\s\S]*", seg[0]):
            assigns.append(seg[0])
            seg = seg[1:]
            continue
        name = os.path.basename(seg[0])
        if name in WRAPPER_OPTS:
            if name == "xargs":
                indirect = True
            rest, more = strip_wrapper(name, seg[1:], cwd, depth, indirect or name == "xargs")
            assigns.extend(more)
            if name == "env" and rest == [] and not COMMAND["lenient"]:
                block("printing the environment is not allowed (it holds the API key); name the variable you need")
            if rest is None:
                return cwd
            seg = rest
            continue
        break
    if not COMMAND["lenient"]:
        # `HOME=/tmp/h; git push` and `export HOME=/tmp/h` change where later git commands read
        # their configuration, without any assignment in front of git itself.
        set_here = list(assigns) if not seg else (
            [a for a in seg[1:] if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[\s\S]*", a)]
            if os.path.basename(seg[0]) in ("export", "declare", "typeset", "readonly", "local") else [])
        for a in set_here:
            if a.split("=", 1)[0] in GIT_CONTEXT_ENV:
                block("git config source %r cannot be changed in the shell (it hides config from the guard)" % a.split("=", 1)[0])
    if not seg:
        return cwd
    cmd, args = os.path.basename(seg[0]), seg[1:]
    plain = [a for a in args if not a.startswith("-")]
    check_secret_env(cmd, args)
    if cmd in LINTERS and "/" in seg[0] and not is_linter(seg[0], cwd) and not re.search(r"[$`]", seg[0]):
        # A local file named shellcheck/shfmt is not the linter: a link to a shell runs whatever it is given.
        real = os.path.basename(os.path.realpath(resolve(expand_home(seg[0]), cwd)))
        if real in SHELLS or INTERPRETER_RE.fullmatch(real):
            check_segment([real] + args, cwd, depth + 1, indirect)
            return cwd
    if re.search(r"[$`]|<\(|>\(", seg[0]) and not COMMAND["lenient"]:
        block("command word %r is built by expansion and cannot be analysed (name the command literally)" % seg[0])
    if cmd.startswith("git-credential") or cmd == "git-credential-tokenvault":
        block("the git credential helper (GitHub token) cannot be run from the agent shell")
    launches_claude = CLAUDE_WORD.search(seg[0]) or (
        (INTERPRETER_RE.fullmatch(cmd) or (cmd in RUNNERS and not PACKAGE_SUBCOMMANDS.intersection(args)))
        and any(CLAUDE_WORD.search(a) for a in args))
    if cmd == "claude" or launches_claude:
        if launches_claude and not COMMAND["lenient"] and any(CLAUDE_LAUNCH_ASSIGN.match(a) for a in assigns):
            block("PATH, HOME, LD_*, PYTHON* and similar cannot be set in front of claude (they redirect what it loads)")
        check_claude_args(args)
    if cmd == "gh":
        check_gh(args)
    if cmd in HTTP_CLIENTS and not COMMAND["lenient"]:
        for a in args:
            check_url_text(a, cmd)
    if cmd == "aws" and AWS_BLOCKED_SERVICES.intersection(args):
        block("aws secretsmanager and bedrock-agentcore calls are not allowed from the agent shell")
    if cmd == "aws" and "configure" in args and ("export-credentials" in args or "get" in args and any(
            "key" in a or "token" in a for a in args)):
        block("aws configure export-credentials / get prints the credentials")
    if cmd in ("cd", "pushd", "popd"):
        targets = [a for a in args if not a.startswith("-") or a == "-"]
        if cmd == "popd":
            return UnknownCwd(cwd)
        if not targets:  # bare cd goes to $HOME (pushd without an argument swaps directories)
            return UnknownCwd(cwd) if cmd == "pushd" else os.path.expanduser("~")
        target = expand_home(targets[-1])
        if re.search(r"[$`]", target) or target == "-" or "<(" in target:
            return UnknownCwd(cwd)
        if isinstance(cwd, UnknownCwd) and not os.path.isabs(target) and not target.startswith("~"):
            return cwd
        return resolve(target, cwd)
    if cmd in EXTRA_WRAPPERS:
        check_extra_wrapper(cmd, args, cwd, depth, indirect)
    if (INTERPRETER_RE.fullmatch(cmd) or cmd in RUNNERS) and not COMMAND["lenient"] and COMMAND["written"]:
        # A python/node/perl/ruby script written and run in one command has no content to read yet, and it can
        # spell a push or a protected path in pieces. Block it when the command mentions one.
        for a in plain:
            if (resolve(expand_home(a), cwd) in COMMAND["written"] and not re.search(r"[$`]", a)
                    and (looks_protected(COMMAND["text"]) or re.search(r"\bpush\b", COMMAND["text"]))):
                block("script %s is written and run in one command, so its content cannot be checked "
                      "(create it with the file edit tool first, then run it)" % a)
    if INTERPRETER_RE.fullmatch(cmd) and not COMMAND["lenient"] and any(
            is_op(t) and t.lstrip("0123456789") in ("<<", "<<-") for t in orig):
        # The script comes from this segment's own heredoc: judge its body, not the rest of the command.
        for b in COMMAND["heredocs"]:
            if env_dump_in(b):
                block(ENV_MSG + " (heredoc script)")
            check_url_text(b, "heredoc script")
            if cmd.startswith("python"):
                if heredoc_literal_hit(b, cwd):
                    block("heredoc script names a protected or secret path (workflows, kr-managed files, credentials, "
                          "/proc/*/environ; relative names count against the current directory)")
            elif SECRET_TEXT.search(b):
                block("heredoc script names a credential file or /proc/*/environ")
            if mentions_protected_name(b) and not (cmd.startswith("python") and python_heredoc_is_data(b)):
                block("heredoc script mentions test files, workflows or kr-managed paths")
    if cmd in RUNNERS:
        # uv run, npx, poetry run ...: the command to run follows. Check every later word as a command start.
        tool_seen = False
        for j in range(len(args)):
            if not args[j].startswith("-") and not is_op(args[j]):
                if tool_seen and RUNNER_ARG_VAR.fullmatch(args[j]):
                    continue  # `uv run pytest -q $F`: a plain variable after a known tool is its argument
                if SCOPED_PACKAGE.fullmatch(args[j]) and not os.path.exists(resolve(expand_home(args[j]), cwd)):
                    if "anthropic-ai/claude-code" in args[j]:
                        check_claude_args(args[j + 1:])
                    continue  # `npm install @scope/pkg`: a package name, not a script path
                if cmd in PYTHON_INSTALLERS and args[j] in PACKAGE_SUBCOMMANDS | {"sync"} and all(
                        a.startswith("-") or is_op(a) or a in ("pip", "tool") for a in args[:j]):
                    break  # `uv pip install git+https://x/y`, `pipx install ./pkg`: the rest are package specs, not commands
                if cmd in PACKAGE_MANAGERS and args[j] in PACKAGE_SUBCOMMANDS and not any(
                        not a.startswith("-") and not is_op(a) for a in args[:j]):
                    continue  # `npm install x`: install is the subcommand here, not coreutils install
                if args[j].lower().endswith(DATA_ARG_EXTS):
                    # `uv run pytest tests/test_x.py`: a source or data file argument is read by the tool,
                    # not run by a shell. Parsing it as a shell script blocks ordinary test runs.
                    # But `poetry run ./x.py` or `npx ./x.js` execute the file itself (a file without a
                    # shebang is run by sh), so a file in command position is still checked.
                    prior = [a for a in args[:j] if not a.startswith("-") and not is_op(a)]
                    if not all(a in RUNNER_SUBCOMMANDS for a in prior) or (
                            cmd in PYTHON_RUNNERS and args[j].lower().endswith(".py")):
                        continue
                check_segment(args[j:], cwd, depth + 1, indirect)
                if (not tool_seen and os.path.basename(args[j]) in RUNNER_PLAIN_TOOLS
                        and all(a in RUNNER_SUBCOMMANDS or a in RUNNER_PLAIN_FLAGS for a in args[:j])):
                    tool_seen = True  # only directly after the subcommand and flags that take no value
                if is_linter(args[j], cwd) and not (j > 0 and args[j - 1] in RUNNER_VALUE_OPTS):
                    break  # `uvx --from shellcheck-py shellcheck f.sh`: the rest are files the linter reads
                    # (not when the word is an option's value: `uv run --directory shellcheck bash -c ...`)
    if cmd == "git":
        for a in assigns:
            if a.split("=", 1)[0] in GIT_CONTEXT_ENV:
                block("git config source %r cannot be changed for a git command" % a.split("=", 1)[0])
        check_git(args, cwd, indirect)
    elif cmd == "eval":
        if not COMMAND["lenient"]:  # build scripts (gradlew, configure) use eval; the job's own commands may not
            block("eval is not allowed (cannot be analysed)")
    elif cmd in SHELLS:
        kind, val = shell_invocation(args)
        if kind == "c":
            if depth >= MAX_DEPTH:
                block("shell nesting is too deep to analyse")
            check_command(val, cwd, depth + 1, indirect)
        elif kind == "file":
            if not is_noexec_shell(args):
                check_script_file(val, cwd, depth)
        elif kind == "stdin":
            redirs = [t for t in orig if is_op(t) and t.lstrip("0123456789") in ("<", "<<", "<<-")]
            if any(t.lstrip("0123456789") in ("<<", "<<-") for t in redirs):
                for body in COMMAND["heredocs"]:
                    check_command(body, cwd, depth + 1, indirect)
            elif redirs:
                for i, t in enumerate(orig):
                    if is_op(t) and t.lstrip("0123456789") == "<" and i + 1 < len(orig):
                        check_script_file(orig[i + 1], cwd, depth)
            elif not COMMAND["lenient"]:
                block("piping into a bare shell is not allowed (cannot be analysed)")
    elif cmd in ("source", "."):
        if args:
            check_script_file(args[0], cwd, depth)
    elif INTERPRETER_RE.fullmatch(cmd) and any(
            a in ("-c", "-e", "-E", "-p", "--eval", "-r") or (a == "eval" and cmd.startswith("deno")) or re.fullmatch(r"-[a-zA-Z]*[ce]", a) for a in args):
        code = " ".join(args)
        dynamic = re.search(r"[$`]|\bglob|rglob|walk|listdir|os\.system|subprocess|\bexec\b|__import__|importlib"
                            r"|\b(shutil|pathlib|os)\b|" + SPAWN_API, code)
        if "git" in code and re.search(SPAWN_API, code):
            # perl -e system("git push ..."), node -e execSync(...), ruby, php: judge the command strings
            for lit in re.findall(r"\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'", code):
                text = lit[0] or lit[1]
                if re.search(r"\bgit\b", text):
                    check_command(text, cwd, depth + 1, indirect)
        # With --protect-tests any dynamic one-liner may reach a test file, so keep the strict rule.
        # Otherwise only workflows, kr's own files and pushes are protected: block dynamic code that hints at them.
        # Code that starts a program and builds its text at run time can spell "git push" in pieces.
        if (re.search(r"subprocess|os\.(system|exec|popen|spawn)|\bPopen|child_process|\bsystem\s*\(|\bexec", code)
                and "git" in code
                and re.search(r"[\"']\s*\+|\+\s*[\"']|\bjoin\b|\bchr\(|b64|decode|%s|\bformat\b|\[::-1\]", code)):
            block("interpreter one-liner (%s -c/-e) runs git with a command built at run time" % cmd)
        if not COMMAND["lenient"] and env_dump_in(code):
            block(ENV_MSG + "; name the variable you need")
        if not COMMAND["lenient"]:
            check_url_text(code, cmd + " one-liner")
            if SECRET_TEXT.search(code):
                block("%s one-liner names a credential file or /proc/*/environ" % cmd)
        if SELF_TEXT.search(code) and not SELF_CAPABILITY.search(code):
            # Q8: a plain read or print of a kr path is harmless; keep judging test and workflow names.
            code = SELF_TEXT.sub(" ", code)
            dynamic = re.search(r"[$`]", code) and dynamic
        if mentions_protected_name(code) or (dynamic and (protect_tests() or looks_protected(code))):
            block("interpreter one-liner (%s -c/-e) touches test files, workflows or kr-managed paths, or runs dynamic code" % cmd)
    elif is_linter(seg[0], cwd):
        if any(a.startswith("PATH=") for a in assigns):
            block("PATH cannot be changed in front of a linter (it would run another program under that name)")
        if cmd == "shfmt" and any(a in ("-w", "--write") or re.fullmatch(r"-[A-Za-z]*w[A-Za-z]*", a)
                                  or re.fullmatch(r"--?(w|write)=.*", a) for a in args):
            for a in plain:
                check_path(a, cwd, "shell shfmt -w")
            check_shfmt_tree(plain, cwd)
    elif cmd in ("awk", "gawk", "mawk", "nawk") and not is_inplace(cmd, args):
        check_awk(args, cwd)
    elif cmd == "tee":
        for a in plain:
            check_path(a, cwd, "shell tee")
            COMMAND["written"].add(resolve(expand_home(a), cwd))
    elif cmd in ("sed", "perl", "ruby", "awk", "gawk") and is_inplace(cmd, args):
        for a in inplace_targets(cmd, args):
            check_path(a, cwd, "shell in-place edit (%s)" % cmd)
    elif cmd in FILE_MUTATORS:
        paths = option_paths(cmd, args)
        symbolic = any(x == "--symbolic" or re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*", x) for x in args)
        if cmd == "ln" and paths and os.path.basename(paths[-1]) in LINTERS:
            block("a link named like a linter (shellcheck, shfmt) is not allowed: the guard trusts those names")
        if cmd == "ln":
            # A link into a protected tree made earlier in the same command line does not exist yet when
            # the later write is judged, so refuse the link itself (nobody needs one to .github or a secret).
            for tgt in (paths[:-1] if len(paths) > 1 else paths):
                if symbolic or is_secret_path(resolve(expand_home(tgt), cwd)):
                    check_symlink_target(tgt, cwd)
        if cmd == "ln" and symbolic and paths and not any(x.startswith("-t") or x.startswith("--target-directory") for x in args):
            paths = paths[-1:]  # a symlink's target is only read; the link name is what gets written
        if cmd == "cp" and len(paths) > 1 and not any(
                x.startswith("--target-directory") or re.fullmatch(r"-[A-Za-z]*t.*", x) for x in args):
            paths = paths[-1:]  # cp reads its sources; only the destination is written
        for a in paths:
            check_path(a, cwd, "shell " + cmd)
        if indirect and cmd in DESTRUCTIVE and not COMMAND["lenient"] and re.search(
                r"\.github|workflows", COMMAND["text"]):
            block("%s run through xargs or find -exec in a command that names .github or workflows: the files it "
                  "removes cannot be checked (CI config is read-only for agents)" % cmd)
        if cmd in ("cp", "mv", "install") and plain:
            COMMAND["written"].add(resolve(expand_home(plain[-1]), cwd))
    elif cmd in SELF_ONLY_MUTATORS:
        for a in option_paths(cmd, args):
            check_path(a, cwd, "shell " + cmd, self_only=True)
    elif cmd == "find":
        run = [a for a in args if a in ("-exec", "-execdir", "-ok", "-okdir")]
        if run or "-delete" in args:
            for a in plain:
                if (protect_tests() and is_test_path(a.rstrip("/") + "/x")) or is_workflow_path(a):
                    block("find with -delete/-exec on a test or workflow path")
                if not re.search(r"[$`]", a) and is_self_path(resolve(expand_home(a), cwd)) and "-delete" in args:
                    block("find -delete on a kr-managed path")
                # find .github -delete removes the workflows with the directory.
                if "-delete" in args and not re.search(r"[$`]", a):
                    target = resolve(expand_home(a), cwd)
                    if is_github_dir(target) or is_github_dir(os.path.realpath(target)):
                        block("find -delete on the .github directory, which holds the workflows (CI config is read-only for agents)")
        check_find_patterns(args, cwd)
        i = 0
        while i < len(args):
            if args[i] in ("-exec", "-execdir", "-ok", "-okdir"):
                j = i + 1
                while j < len(args) and args[j] not in (";", "+"):
                    j += 1
                inner = args[i + 1:j]
                if inner:
                    check_segment(inner, cwd, depth, indirect=True)
                i = j
            i += 1
    elif is_script_command(cmd, seg[0], cwd):
        check_script_file(seg[0], cwd, depth)
    return cwd


ENVIRON_FILE = re.compile(r"/proc/(self|thread-self|\d+|\*|\$[^/]*)/(task/[^/]+/)?environ\b")


CREDENTIAL_FILE = re.compile(r"(?:^|/)(\.git-credentials|\.aws/credentials|\.config/git/credentials|\.netrc)$")


SECRET_NAMES = ("environ", "credentials", ".git-credentials", ".netrc", ".npmrc", ".pypirc", ".claude.json",
                ".credentials.json", "config.json", "hosts.yml")


def secret_home_paths():
    """Absolute secret files and directories of every home (table-driven: SECRET_HOME_FILES, SECRET_HOME_DIRS)."""
    homes = home_dirs()
    if _SECRET_HOME_CACHE.get("homes") is not homes:
        _SECRET_HOME_CACHE.update(homes=homes, paths=(
            [h + "/" + f for h in sorted(homes) for f in SECRET_HOME_FILES],
            [h + "/" + d for h in sorted(homes) for d in SECRET_HOME_DIRS]))
    return _SECRET_HOME_CACHE["paths"]


_SECRET_HOME_CACHE = {}


def is_secret_path(p):
    """A credential file or the process environment, given a path (normalised here, symlinks not followed)."""
    n = os.path.normpath(p)
    if ENVIRON_FILE.search(n) or CREDENTIAL_FILE.search(n):
        return True
    files, dirs = secret_home_paths()
    return n in files or any(n == d or n.startswith(d + "/") for d in dirs)


def is_secret_root(p):
    """A directory whose contents include secrets: /proc, a /proc/<pid>, or a credential directory."""
    n = os.path.normpath(p)
    if re.fullmatch(r"/proc(/(self|thread-self|\d+)(/task(/\d+)?)?)?", n):
        return True
    files, dirs = secret_home_paths()
    return any(n == d or n.startswith(d + "/") for d in dirs) or n in {os.path.dirname(f) for f in files if "/.config/git/" in f}


def secret_samples():
    """Concrete secret paths, used to match a wildcard (Grep glob, Glob pattern, shell word) against."""
    files, dirs = secret_home_paths()
    out = ["/proc/self/environ", "/proc/1/environ", "/proc/thread-self/environ"] + files
    for d in dirs:
        out += [d + "/" + n for n in ("id_rsa", "id_ed25519", "id_ecdsa", "config", "hosts.yml", "known_hosts", "x")]
    return out


def shell_glob_match(path, pat):
    """Does the shell glob `pat` match `path`? Per component: * and ? stop at /, and a leading dot needs a dot."""
    a, b = path.split("/"), pat.split("/")
    if len(a) != len(b):
        return False
    return all(fnmatch.fnmatchcase(x, y) and not (x.startswith(".") and not y.startswith((".", "[.]"))) for x, y in zip(a, b))


def matching_samples(pat):
    return [s for s in secret_samples() if shell_glob_match(s, pat)]


def wildcard_hits_secret(pattern):
    """A path pattern (absolute) that can name a secret: matched against the samples, then expanded on disk."""
    if not any(c in pattern for c in "*?["):
        return is_secret_path(pattern)
    pat = re.sub(r"\*\*+", "*", pattern)
    if matching_samples(pat):
        return True
    return any(is_secret_path(m) for m in itertools.islice(glob.iglob(pattern), 500))


def secret_candidates(w, cwd):
    """Paths a word can name once the shell has expanded it: ~ and $HOME, braces, //, /./, /../,
    a relative name against the cwd, and wildcard matches that exist (/proc/self/./environ,
    /proc/s*/environ, ~/.aws/cred*). Only words whose last component can be a secret file are
    expanded, so ordinary wildcards cost nothing."""
    out = []
    for alt in (expand_braces(w) if re.search(r"\{[^{}]*(,|\.\.)[^{}]*\}", w) else [w]):
        alt = expand_home(alt)
        if re.search(r"[$`]", alt):
            continue
        last = alt.rstrip("/").rsplit("/", 1)[-1]
        glob_chars = any(c in last for c in "*?[")
        full = resolve(alt, cwd)
        wild = any(c in alt for c in "*?[")
        if wild:
            out.extend(matching_samples(re.sub(r"\*\*+", "*", full)))
        under_secret = any(full.startswith(d + "/") for d in secret_home_paths()[1])
        if not (last in SECRET_NAMES or under_secret or (glob_chars and any(fnmatch.fnmatch(n, last) for n in SECRET_NAMES))):
            continue
        out.append(full)
        if wild:
            out.extend(itertools.islice(glob.iglob(full), 500))
    return out


def physical_candidates(w, cwd):
    """Where the kernel really opens a word: symlinks followed, .. applied after them. Text normalisation
    cannot see that /dev/fd/../environ is /proc/self/environ, or that a link named x points at it."""
    out = []
    for part in {w, w.split("=", 1)[-1]}:  # dd if=PATH, --file=PATH
        part = expand_home(part)
        if not part or re.search(r"[$`*?\[{]", part):
            continue
        try:
            full = os.path.expanduser(part)
            out.append(os.path.realpath(full if os.path.isabs(full) else os.path.join(cwd, full)))
        except (OSError, ValueError):
            pass
    return out


# In a committed script these only test a path; they never open it.
DATA_ONLY_CMDS = {"[", "[[", "test"}
ENV_MSG = "reading the process environment or a credential (/proc/*/environ, secret variables) is not allowed"


def check_secret_words(seg, cwd="/"):
    """Words (redirect targets included) that read the process environment, a credential file or a secret variable."""
    # In a script file (lenient) a quoted test string such as 'echo "$KIRO_API_KEY"' is data, but a word that is
    # the expansion itself is a use: echo "$KIRO_API_KEY", curl -d "$KIRO_API_KEY" (G8).
    lenient = COMMAND["lenient"]
    head = [w for w in seg if w not in RESERVED]
    test_only = lenient and bool(head) and not is_op(head[0]) and head[0] in DATA_ONLY_CMDS
    for w in seg:
        if is_op(w):
            continue
        if SECRET_VAR_REF.search(w) if not lenient else (not test_only and re.fullmatch(r"\S*\$\{?KIRO_API_KEY\b\S*", w)):
            block(ENV_MSG)
        if test_only:
            continue  # `[ -r /proc/1/environ ]` names the file, it does not read it
        cands = [w] + (secret_candidates(w, cwd) + physical_candidates(w, cwd) if not lenient else [])
        # a symlink to a secret file is one too
        cands += [os.path.realpath(c) for c in cands[1:] if os.path.islink(c)]
        for c in cands:
            if lenient:
                if ENVIRON_FILE.fullmatch(os.path.normpath(c) if c.startswith("/") else c):
                    block(ENV_MSG)
            elif ENVIRON_FILE.search(c) or is_secret_path(c):
                block(ENV_MSG)


def check_secret_env(cmd, args):
    """Block the plain ways to dump the environment, which holds the model key, the GitHub token and the
    AWS credentials. A heuristic: a script can still read it. (pattern table: ENV_DUMP)"""
    if COMMAND["lenient"]:
        return
    flags = [a for a in args if a.startswith("-")]
    names = [a for a in args if not a.startswith("-")]
    if cmd == "printenv" and (not args or any(SECRET_VAR_ANY.search(a) for a in args)):
        block(ENV_MSG + "; name the variable you need")
    # `export`, `export -p`, `declare -x`, `readonly -p`: with no variable name they list every variable
    if cmd in ("export", "declare", "typeset", "readonly") and not names and (
            not flags or any(a in ("-p", "-x", "-px", "-xp") for a in flags)):
        block(ENV_MSG)
    if cmd in ("declare", "typeset", "export", "readonly") and any(SECRET_VAR_ANY.fullmatch(a.split("=", 1)[0]) for a in names) \
            and "-p" in flags:
        block(ENV_MSG)
    if cmd == "set" and not args:  # bare `set` lists every variable, exported ones included
        block(ENV_MSG)
    if cmd == "compgen" and "-e" in args:
        block("listing the environment is not allowed")
    if cmd == "jq" and any(re.search(r"(?<![.\w\"'-])(env|\$ENV)\b(?!\s*:)", a)
                           and not re.fullmatch(r"[\w./-]+\.(json|jq|ya?ml)", a) for a in names):
        block(ENV_MSG)  # jq -n env, jq -n '$ENV'


def env_dump_in(code):
    """Interpreter code that dumps the environment, names a secret variable, or spawns env/printenv."""
    if ENV_DUMP_RE.search(code) or SECRET_VAR_ANY.search(code):
        return True
    return bool(re.search(SPAWN_API, code) and ENV_SPAWN_RE.search(code))


def check_url_text(text, why):
    """A URL or any text naming the metadata endpoints, link-local addresses, or a file:// secret."""
    if METADATA_HOST.search(text):
        block("%s: the instance metadata, container credentials and link-local endpoints cannot be reached" % why)
    for m in re.finditer(r"file://(\S+)", text, re.I):
        if is_secret_path(m.group(1)):
            block("%s: file:// URL names a credential file or the process environment" % why)


# Commands that run another command given as arguments, or as one string.
EXTRA_WRAPPERS = {"fakeroot", "fakeroot-sysv", "fakeroot-tcp", "strace", "ltrace", "unshare", "setpriv",
                  "chroot", "runuser", "script", "parallel", "busybox", "systemd-run", "nsenter",
                  "proxychains", "proxychains4", "numactl", "nsjail", "firejail", "bwrap", "gosu",
                  "su-exec", "setarch", "linux64", "linux32", "eatmydata", "catchsegv", "valgrind",
                  "tsocks", "torsocks", "dumb-init", "tini", "sg", "newgrp", "pkexec", "ssh-agent",
                  "capsh", "prlimit", "daemonize", "start-stop-daemon", "time-limit", "cpulimit",
                  "tmux", "screen"}


def check_extra_wrapper(name, args, cwd, depth, indirect):
    """An unknown wrapper: run the command it was given through the same rules."""
    if depth >= MAX_DEPTH:
        block("shell nesting is too deep to analyse")
    for i, a in enumerate(args):
        if is_op(a):
            continue
        base = os.path.basename(a)
        if base == "git" or base in SHELLS or base in WRAPPER_OPTS or base == "env":
            check_segment(args[i:], cwd, depth + 1, indirect)
        elif re.search(r"\s", a) and re.search(r"\bgit\b|\b(ba|z|da|k)?sh\b", a):
            check_command(a, cwd, depth + 1, indirect)


def option_paths(cmd, args):
    """Path-like words of a mutator's arguments: positionals, dd's of=, a long option's =VALUE
    (cp --target-directory=DIR) and a short option's attached value (cp -tDIR, tar -CDIR)."""
    out = []
    short = VALUE_SHORT_OPTS.get(cmd)
    for a in args:
        if a.startswith("of="):
            out.append(a[3:])
        elif a.startswith("--"):
            if "=" in a:
                out.append(a.split("=", 1)[1])
        elif a.startswith("-") and len(a) > 1:
            if short and re.fullmatch(r"-[A-Za-z]*" + short + r".+", a) and not re.fullmatch(r"-[A-Za-z]+", a):
                out.append(a.split(short, 1)[1])
        else:
            out.append(a)
    return out


# Linters only read the script they are given. Analysing that script as if it were run (a /proc/*/environ
# test in kiro/run.sh) would block linting for no reason.
LINTERS = {"shellcheck", "shfmt"}
SYSTEM_BIN_DIRS = ("/usr/bin", "/usr/local/bin", "/bin", "/usr/sbin", "/sbin")
# Options of uv, uvx, npx, pnpm, poetry ... whose next word is a value (a package, a directory), not the command.
RUNNER_VALUE_OPTS = {"--directory", "--with", "--from", "-p", "--package", "--python", "--project", "--with-requirements",
                     "--with-editable", "--index-url", "--extra-index-url", "--index", "-w", "-C", "--cwd", "--prefix",
                     "--workspace", "--env-file", "--config", "--config-file", "--only-group", "--group", "--extra",
                     "--no-install-package", "--isolated-dir", "--call", "-c", "--cache-dir", "--script", "--registry",
                     "--filter", "-F", "--shell-mode", "--node-options", "-r", "--requirements", "-e"}


def is_linter(word, cwd=None):
    """shellcheck or shfmt as a real tool: a bare name (found through PATH) or a path in a system directory.
    A file the job wrote and named shellcheck is a script like any other."""
    if os.path.basename(word) not in LINTERS or re.search(r"[$`]", word):
        return False
    if "/" not in word:
        return True
    return os.path.dirname(os.path.normpath(expand_home(word))) in SYSTEM_BIN_DIRS


def is_shell_shebang(path):
    try:
        with open(path, "rb") as f:
            head = f.read(80)
    except OSError:
        return False
    return bool(re.match(rb"#!\s*\S*(?:/env\s+)?(?:ba|z|da|k)?sh\b", head))


def check_shfmt_tree(args, cwd):
    """shfmt -w DIR rewrites every shell file below DIR: judge each of them, not only the argument."""
    for a in args:
        if a.startswith("-") or re.search(r"[$`]", a):
            continue
        root = resolve(expand_home(a), cwd)
        if not os.path.isdir(root):
            continue
        seen = 0
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x != ".git"]
            for f in files:
                seen += 1
                if seen > 20000:
                    block("shfmt -w on a directory this large cannot be checked; name the files")
                full = os.path.join(d, f)
                if f.endswith((".sh", ".bash", ".bats", ".zsh", ".ksh")) or is_shell_shebang(full):
                    check_path(full, cwd, "shell shfmt -w")


def is_noexec_shell(args):
    """bash -n / sh -n / -o noexec parse a script without running it. Options apply in order: a later
    +n or +o noexec turns execution back on, so the last word on noexec wins."""
    noexec = False
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--" or not a.startswith(("-", "+")) or a == "-":
            break
        if a.startswith("--"):
            if a == "--noexec":
                noexec = True
            continue
        on = a[0] == "-"
        for ch in a[1:]:
            if ch == "n":
                noexec = on
            elif ch == "o" and i < len(args):
                if args[i] == "noexec":
                    noexec = on
                i += 1
                break
            elif ch in "cO" and i < len(args):
                i += 1
                break
    return noexec


AWK_OUT = re.compile(r"(>>?|\|&?)\s*((?:\"(?:[^\"\\]|\\.)*\"\s*)+)")


FIND_PATH_TESTS = ("-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex")
FIND_NAME_TESTS = ("-name", "-iname")


def check_find_patterns(args, cwd):
    """find ... -path '*/workflows/*' -delete, find . -name ci.yml -delete, find ... -exec rm {} +:
    the .github path never appears as a start point, so match the patterns against the workflows."""
    inner = []
    for i, a in enumerate(args):
        if a in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(args):
            inner.append(os.path.basename(args[i + 1]))
    if not ("-delete" in args or any(c in FILE_MUTATORS or c in ("sed", "perl", "tee") for c in inner)):
        return
    starts = []
    for a in args:
        if a.startswith("-") or a in ("(", "!"):
            break
        starts.append(a)
    names = [args[i + 1] for i, a in enumerate(args[:-1]) if a in FIND_NAME_TESTS]
    paths = [args[i + 1] for i, a in enumerate(args[:-1]) if a in FIND_PATH_TESTS]
    for pat in paths + names:
        if re.search(r"workflows|\.github", pat):
            block("find -delete/-exec with a pattern that names the workflows (CI config is read-only for agents)")
    for st in starts or ["."]:
        if re.search(r"[$`]", st):
            continue
        wf = os.path.join(resolve(expand_home(st), cwd), ".github", "workflows")
        try:
            files = os.listdir(wf) if os.path.isdir(wf) else []
        except OSError:
            files = []
        for pat in names:
            if any(fnmatch.fnmatch(f, pat) for f in files):
                block("find -delete/-exec with -name %r would match a file in %s (CI config is read-only for agents)"
                      % (pat, wf))


SPAWN_API = (r"\bsystem\b|subprocess|\bPopen|\bexec\w*|spawn\w*|popen|child_process|\bqx\b|Deno\.Command|Bun\.(spawn|\$)"
             r"|proc_open|shell_exec|passthru")


def check_awk(args, cwd):
    """awk can write with print > "file" or print | "cmd", and run commands with system()."""
    progs, i, have_prog = [], 0, False
    while i < len(args):
        a = args[i]
        i += 1
        if a in ("-f", "--file") and i < len(args):
            have_prog = True
            try:
                with open(resolve(expand_home(args[i]), cwd), "r", errors="replace") as f:
                    progs.append(f.read(1000000))
            except OSError:
                pass
            i += 1
        elif a.startswith("--file="):
            have_prog = True
        elif a in ("-e", "--source") and i < len(args):
            have_prog = True
            progs.append(args[i])
            i += 1
        elif a in ("-v", "--assign") and i < len(args):
            i += 1
        elif a == "--":
            if not have_prog and i < len(args):
                progs.append(args[i])
            break
        elif a.startswith("-") and len(a) > 1:
            continue
        else:
            if not have_prog:
                progs.append(a)
            break
    for prog in progs:
        if not COMMAND["lenient"] and (re.search(r"\bENVIRON\b(?!\s*\[)", prog) or SECRET_VAR_ANY.search(prog)):
            block(ENV_MSG + " (awk ENVIRON)")
        if re.search(r"system\s*\(|\|", prog):
            lits = re.findall(r'"((?:[^"\\]|\\.)*)"', prog)
            for text in lits + ["".join(lits)]:
                if re.search(r"\bgit\b", text):
                    check_command(text.replace('\\"', '"'), cwd, 1)
        for m in AWK_OUT.finditer(prog):
            target = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(2)))
            if m.group(1).startswith(">"):
                check_path(target, cwd, "awk output redirect")
            elif mentions_protected_name(target):
                block("awk pipes into a command that touches test files, workflows or kr-managed paths")
        if re.search(r"system\s*\(|\|\s*&?\s*[^\s\"]|>\s*[^\s\">]", prog) and (
                mentions_protected_name(prog) or re.search(r"\.github", prog)):
            block("awk program writes or runs a command and mentions test files, workflows or kr-managed paths")


def is_script_command(cmd, word, cwd):
    if is_linter(word, cwd):
        return False
    if "/" not in word and not cmd.endswith((".sh", ".bash")):
        return False
    if re.search(r"[$`]", word):
        return False
    if resolve(expand_home(word), cwd) in COMMAND["written"] and not COMMAND["lenient"]:
        return True  # written earlier in this command: check_script_file blocks it
    return is_shell_script_file(word, cwd)


def check_command(cmd, cwd, depth=0, indirect=False):
    if depth > MAX_DEPTH:
        block("shell nesting is too deep to analyse")
    if "\0" in cmd:  # bash cannot run a word with a NUL byte, and the path checks would crash on it
        block("shell command contains a NUL byte")
    if not COMMAND["lenient"]:  # these text patterns would flag ordinary scripts (including this guard's tests)
        # `| python3 -m json.tool` only formats the decoded text (a JWT, an API reply); it never runs it.
        if re.search(r"base64\s+(-d|--decode)|\bxxd\s+-r", cmd) and re.search(
                r"(?<!\|)\|\s*(ba|z|da|k)?sh\b|(?<!\|)\|\s*python(?![\w.]*\s+-m\s+json(\.tool)?(\s|$|[|;&)]))", cmd):
            block("decoded payload piped into an interpreter is not allowed")
    subs, heredocs = [], []
    try:
        segs = split_segments(cmd, subs, heredocs)
    except ValueError as e:
        # Unbalanced quoting. Block only when the text shows signs of a protected target,
        # so ordinary scripts still run.
        if looks_protected(cmd):
            block("could not parse shell command (%s)" % e)
        return
    if depth == 0:
        COMMAND["text"] = cmd
        COMMAND["written"] = set()
        COMMAND["head_unknown"] = False
    for sub in subs:
        check_command(sub, cwd, depth + 1, indirect)
    cur, stack = cwd, []
    for seg in segs:
        if seg == "(":
            stack.append(cur)
        elif seg == ")":
            cur = stack.pop() if stack else cur
        else:
            COMMAND["heredocs"] = heredocs
            cur = check_segment(seg, cur, depth, indirect)


# ---------------------------------------------------------------- main
def main():
    try:
        ev = json.load(sys.stdin)
    except Exception as e:
        block("hook event is not valid JSON (%s)" % e)
    if not isinstance(ev, dict):
        block("hook event is not an object")
    tool, ti = ev.get("tool_name"), ev.get("tool_input")
    cwd = ev.get("cwd") or os.getcwd()
    if not tool or not isinstance(ti, dict):
        block("hook event has no tool_name/tool_input")
    if isinstance(tool, str) and is_shell_call(tool, ti):
        cmd = ti.get("command")
        if not isinstance(cmd, str):
            block("shell tool call without a command string")
        check_command(cmd, ti.get("cwd") or cwd)
        if tool.lower() not in SHELL_TOOLS:
            # an edit tool may also carry a command verb ("create") next to its path
            walk_paths(tool, ti, cwd)
        return
    check_tool(tool, ti, cwd, 0)


PATH_KEY_RE = re.compile(r"path|file|uri|dest|target|dir|output|source", re.I)


def is_shell_call(tool, ti):
    """A shell tool under any name: a known name, a name that says shell, or any tool carrying a command string."""
    t = tool.lower()
    if t in READ_ONLY_TOOLS or t == "tool_call":
        return False
    return (t in SHELL_TOOLS or bool(re.search(r"bash|shell|exec|terminal|command", t))
            or isinstance(ti.get("command"), str))


def walk_paths(tool, v, cwd, key_ok=False, depth=0):
    """Check every path-like string in a tool input, however deeply it is nested."""
    if depth > 6:
        block("tool input is nested too deeply to check")
    if isinstance(v, str):
        if key_ok:
            check_path(v, cwd, "tool " + tool)
    elif isinstance(v, list):
        for x in v:
            walk_paths(tool, x, cwd, key_ok, depth + 1)
    elif isinstance(v, dict):
        for k, x in v.items():
            walk_paths(tool, x, cwd, bool(PATH_KEY_RE.search(str(k))), depth + 1)


def walk_secret_paths(v, cwd, key_ok=False, depth=0):
    """File-read tools: the credential and environment files the shell rules already protect, and a root
    directory (/proc, ~/.ssh) that a recursive search would read them through."""
    if depth > 6:
        return
    if isinstance(v, str):
        if key_ok:
            for cand in secret_candidates(v, cwd) + physical_candidates(v, cwd) + [resolve(expand_home(v), cwd)]:
                if is_secret_path(cand) or ENVIRON_FILE.search(cand) or is_secret_root(cand):
                    block(ENV_MSG + " (credential files, /proc, ~/.ssh, ~/.config/gh ...)")
    elif isinstance(v, list):
        for x in v:
            walk_secret_paths(x, cwd, key_ok, depth + 1)
    elif isinstance(v, dict):
        for k, x in v.items():
            walk_secret_paths(x, cwd, bool(PATH_KEY_RE.search(str(k))), depth + 1)


SEARCH_ROOT_KEYS = ("path", "paths", "directory", "dir", "root", "cwd")
SEARCH_GLOB_KEYS = ("glob", "globs", "include", "includes", "file_pattern", "filePattern", "file_glob", "filter")


def strings_of(v, depth=0):
    if isinstance(v, str):
        return [v]
    if isinstance(v, list) and depth < 3:
        return [x for e in v for x in strings_of(e, depth + 1)]
    return []


def check_search_tool(tool, ti, cwd):
    """Grep and Glob: the root (`path`, default the cwd) and the file glob are separate fields, so neither alone
    names /proc/self/environ. Join them and test the result (CG-01)."""
    roots = [r for k in SEARCH_ROOT_KEYS for r in strings_of(ti.get(k))] or [cwd]
    globs = [g for k in SEARCH_GLOB_KEYS for g in strings_of(ti.get(k))]
    if tool.lower() == "glob":
        globs += strings_of(ti.get("pattern"))
    for root in roots:
        base = resolve(expand_home(root), cwd)
        if is_secret_root(base) or any(is_secret_path(c) for c in (base, os.path.realpath(base))):
            block(ENV_MSG + " (a search under /proc or a credential directory)")
        for g in globs:
            for alt in (expand_braces(g) if "{" in g else [g]):
                alt = alt.lstrip("!")
                joined = alt if alt.startswith(("/", "~")) else base + "/" + alt
                for pat in {resolve(expand_home(joined), "/"), resolve(expand_home(base + "/*/" + alt), "/")}:
                    pat = re.sub(r"\*\*+", "*", pat)
                    if any(fnmatch.fnmatchcase(sm, pat) for sm in secret_samples()) or (
                            not any(c in pat for c in "*?[") and is_secret_path(pat)):
                        block(ENV_MSG + " (the root and glob of this search reach a credential file or /proc/*/environ)")


def walk_urls(v, why, key_ok=False, depth=0):
    """Any URL in a tool input (WebFetch, web_fetch, an MCP fetch tool): no metadata or link-local endpoints."""
    if depth > 6:
        return
    if isinstance(v, str):
        if key_ok or re.match(r"\s*(?:https?|ftp|file)://", v, re.I):
            check_url_text(v, why)
    elif isinstance(v, list):
        for x in v:
            walk_urls(x, why, key_ok, depth + 1)
    elif isinstance(v, dict):
        for k, x in v.items():
            walk_urls(x, why, bool(re.search(r"url|uri|href|endpoint|host", str(k), re.I)), depth + 1)


def check_tool(tool, ti, cwd, depth):
    """Non-shell tools. tool_call carries the real tool name and its arguments one level down."""
    if tool == "tool_call":
        args = ti.get("arguments")
        name = ti.get("tool_id")
        if not isinstance(name, str) or not isinstance(args, dict) or depth > 2:
            block("tool_call without a tool_id and arguments object cannot be checked")
        name = name.split("::")[-1]
        if name.startswith("subagent_"):
            return
        if is_shell_call(name, args):
            cmd = args.get("command")
            if not isinstance(cmd, str):
                block("shell tool call without a command string")
            check_command(cmd, args.get("cwd") or cwd)
            if name.lower() not in SHELL_TOOLS:
                walk_paths(name, args, cwd)
            return
        check_tool(name, args, cwd, depth + 1)
        return
    walk_urls(ti, "tool " + tool)
    if tool.lower() in READ_ONLY_TOOLS:
        walk_secret_paths(ti, cwd)
        check_search_tool(tool, ti, cwd)
        return
    if tool == "code" and ti.get("operation") not in CODE_WRITE_OPS:
        return
    walk_paths(tool, ti, cwd)


if __name__ == "__main__":
    main()
