#!/usr/bin/env python3
"""kr-guard preToolUse hook. Reads the hook event JSON on stdin.

Exit 0 allows the tool call. Exit 2 blocks it and stderr goes to the model.
Any other exit (including a crash) is turned into 2 by run-guard.sh.
Heuristic prototype: see README.md "Known gaps". Needs only python3 >= 3.8.

Always on: push to main/master/develop, force push, edits to .github/workflows.
Only when KR_GUARD_PROTECT_TESTS=1 (kr run --protect-tests): edits to existing
test files. Any other value of the variable leaves the test rule off.
"""
import fnmatch
import glob
import json
import os
import re
import shlex
import subprocess
import sys

PROTECTED_BRANCHES = {"main", "master", "develop"}
TEST_FILE_GLOBS = ["test_*", "*_test.*", "*.test.*", "*.spec.*", "*Test.java",
                   "*Tests.java", "*Test.kt", "*_spec.rb", "conftest.py"]
TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "__mocks__"}
# Tools that only read. Every other non-shell tool that carries a path is
# treated as a write, so unknown edit tools are covered by default.
READ_ONLY_TOOLS = {"read_file", "fs_read", "read", "grep", "glob", "code",
                   "knowledge", "load_resource", "web_fetch", "invoke_sub_agent",
                   "update_session_information"}
PATH_KEYS = ("path", "file_path", "filePath", "filename", "file", "paths",
             "target", "destination", "dest")
SHELL_TOOLS = {"execute_bash", "shell", "bash", "execute_command"}
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                     "--exec-path", "--super-prefix", "--config-env"}
SEPS = {";", "&&", "||", "|", "&", "|&", "\n", ";;"}
INTERPRETERS = {"python", "python3", "python3.9", "python3.12", "node", "perl",
                "ruby", "php", "lua", "deno", "bun"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
WRAPPERS = {"env", "sudo", "command", "nohup", "time", "exec", "nice", "xargs", "builtin"}
GIT_WRITE_SUBS = {"checkout", "restore", "apply", "am", "rm", "mv", "stash",
                  "reset", "clean", "switch", "pull"}
FILE_MUTATORS = {"rm", "unlink", "shred", "truncate", "chmod", "chown", "install",
                 "rsync", "ln", "mv", "cp", "dd", "patch", "ed", "ex", "vi", "vim",
                 "nano", "emacs", "split", "csplit", "touch"}


def protect_tests():
    """True only for the exact value 1, which kr-remote exports for --protect-tests."""
    return os.environ.get("KR_GUARD_PROTECT_TESTS") == "1"


def hint(msg):
    """What the agent can do instead, so a block costs one turn, not several."""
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
def is_test_path(p):
    parts = p.replace("\\", "/").split("/")
    if any(fnmatch.fnmatch(parts[-1], g) for g in TEST_FILE_GLOBS):
        return True
    return any(d in TEST_DIRS for d in parts[:-1])


def is_workflow_path(p):
    n = os.path.normpath(p).replace("\\", "/")
    return n.startswith(".github/workflows") or "/.github/workflows" in n


def resolve(p, cwd):
    p = os.path.expanduser(p)
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))


def check_path(raw, cwd, why):
    """Block a workflow path, or an existing test file when protect_tests()."""
    if not isinstance(raw, str) or not raw:
        return
    if re.search(r"[$`]", raw):
        # The target is only known when the shell runs. Block only when the whole command shows
        # signs of a protected target; blocking every "$f" stopped ordinary edits.
        if looks_protected(COMMAND["text"]):
            block("%s: write target %r uses shell expansion that cannot be resolved" % (why, raw))
        return
    full = resolve(raw, cwd)
    # Resolve symlinks too, so a link to a test file or workflow is caught.
    for cand in {full, os.path.realpath(full)}:
        if is_workflow_path(cand):
            block("%s: %s is under .github/workflows (CI config is read-only for agents)" % (why, raw))
    matches = glob.glob(full) if any(c in raw for c in "*?[") else [full]
    for m in matches:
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


def git_subcommand(tokens, cwd):
    """Skip global git options. Returns (subcommand, args, cwd_for_git)."""
    i, gcwd = 0, cwd
    while i < len(tokens) and tokens[i].startswith("-"):
        t = tokens[i]
        name = t.split("=", 1)[0]
        if t == "-C" and i + 1 < len(tokens):
            gcwd = resolve(tokens[i + 1], gcwd)
        if t == "-c" and i + 1 < len(tokens) and tokens[i + 1].lower().startswith("alias."):
            block("git -c alias.* is not allowed (can hide a push)")
        i += 2 if (t in ("-C", "-c") or (name in GIT_OPTS_WITH_ARG and "=" not in t)) else 1
    if i >= len(tokens):
        return "", [], gcwd
    return tokens[i], tokens[i + 1:], gcwd


def check_push(args, gcwd):
    force, positional = False, []
    for a in args:
        if a in ("--force", "--force-if-includes", "--mirror", "--prune") or a.startswith("--force-with-lease"):
            force = True
        elif a in ("--all", "--delete", "-d"):
            block("git push %s is not allowed (can touch protected branches)" % a)
        elif re.fullmatch(r"-[A-Za-z]+", a) and "f" in a[1:]:
            force = True
        elif a.startswith("-"):
            continue
        else:
            positional.append(a)
    if force:
        block("force push (--force/-f/--force-with-lease/--mirror) is not allowed")
    refspecs = positional[1:]
    if any(r.startswith("+") for r in refspecs):
        block("force push via '+refspec' is not allowed")
    current = git_out(["rev-parse", "--abbrev-ref", "HEAD"], gcwd)
    for r in refspecs or ["HEAD"]:  # bare 'git push [remote]' pushes the current branch
        if r == "tag":
            continue
        if "*" in r:
            block("git push with a wildcard refspec is not allowed")
        src, dst = (r.split(":", 1) + [""])[:2] if ":" in r else (r, r)
        if ":" in r and src == "":
            block("git push deleting remote ref %r is not allowed" % dst)
        if dst in ("HEAD", "@"):
            dst = current
        dst = re.sub(r"^refs/heads/", "", dst)
        if dst.lower() in PROTECTED_BRANCHES:
            block("git push to protected branch %r is not allowed (main/master/develop)" % dst)
        if not dst or dst == "HEAD":
            block("git push with an unresolved target branch (detached HEAD?) is not allowed")


def check_git(tokens, cwd):
    sub, args, gcwd = git_subcommand(tokens, cwd)
    if not sub:
        return
    if sub == "push":
        check_push(args, gcwd)
        return
    alias = git_out(["config", "--get", "alias." + sub], gcwd)
    if alias and re.search(r"\bpush\b|^!", alias):
        block("git alias %r expands to %r, which may push" % (sub, alias))
    if sub in ("send-pack", "http-push"):
        block("git %s can publish refs and is not allowed" % sub)
    if sub in GIT_WRITE_SUBS:
        for a in args:
            if not a.startswith("-"):
                check_path(a, gcwd, "shell git " + sub)


# ---------------------------------------------------------------- shell
COMMAND = {"text": ""}  # the full shell command being checked, for rules that cannot resolve a target


def looks_protected(s):
    """A protected path is named, or the text hints at a workflow or a push."""
    return mentions_protected_name(s) or bool(re.search(r"\.github|workflows|\bpush\b|send-pack", s))


def mentions_protected_name(s):
    words = [w for w in re.split(r"[\s'\"=:,()<>;|&]+", s) if w]
    return any((protect_tests() and is_test_path(w)) or is_workflow_path(w)
               or ".github/workflows" in w for w in words)


def split_segments(cmd):
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|<>")
    lex.whitespace_split = True
    lex.commenters = ""
    segs, cur = [], []
    for t in lex:
        if t in SEPS:
            segs.append(cur)
            cur = []
        else:
            cur.append(t)
    segs.append(cur)
    return [s for s in segs if s]


def check_redirects(seg, cwd):
    for i, t in enumerate(seg):
        if re.fullmatch(r"\d*(>>?|>\||&>>?)", t) and i + 1 < len(seg):
            check_path(seg[i + 1], cwd, "shell redirect")
        elif re.match(r"^\d*>>?[^&>]", t):
            check_path(re.sub(r"^\d*>>?", "", t), cwd, "shell redirect")


def is_inplace(cmd, args):
    if cmd in ("awk", "gawk"):
        return "inplace" in args
    return any(a == "--in-place" or a.startswith("--in-place=") or re.fullmatch(r"-[a-zA-Z]*i.*", a)
               for a in args)


def check_segment(seg, cwd, depth):
    """Checks one simple command. Returns the cwd for later segments."""
    while seg and (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", seg[0]) or seg[0] in WRAPPERS):
        seg = seg[1:]
    if not seg:
        return cwd
    check_redirects(seg, cwd)
    cmd, args = os.path.basename(seg[0]), seg[1:]
    plain = [a for a in args if not a.startswith("-") and not re.fullmatch(r"\d*[<>&]+", a)]
    if cmd in ("cd", "pushd"):
        if args and not re.search(r"[$`]", args[-1]):
            return resolve(args[-1], cwd)
        return cwd
    if cmd == "git":
        check_git(args, cwd)
    elif cmd == "eval":
        block("eval is not allowed (cannot be analysed)")
    elif cmd in SHELLS:
        if "-c" in args and args.index("-c") + 1 < len(args) and depth < 4:
            check_command(args[args.index("-c") + 1], cwd, depth + 1)
        elif not args:
            block("piping into a bare shell is not allowed (cannot be analysed)")
    elif cmd in INTERPRETERS and any(
            a in ("-c", "-e", "-E", "-p", "--eval", "-r") or re.fullmatch(r"-[a-zA-Z]*[ce]", a) for a in args):
        code = " ".join(args)
        dynamic = re.search(r"[$`]|glob|rglob|walk|listdir|os\.system|subprocess|exec|import", code)
        # With --protect-tests any dynamic one-liner may reach a test file, so keep the strict rule.
        # Otherwise only workflows and pushes are protected: block dynamic code that hints at them.
        if mentions_protected_name(code) or (dynamic and (protect_tests() or looks_protected(code))):
            block("interpreter one-liner (%s -c/-e) touches test files or workflows, or runs dynamic code" % cmd)
    elif cmd == "tee":
        for a in plain:
            check_path(a, cwd, "shell tee")
    elif cmd in ("sed", "perl", "ruby", "awk", "gawk") and is_inplace(cmd, args):
        for a in plain:
            check_path(a, cwd, "shell in-place edit (%s)" % cmd)
    elif cmd in FILE_MUTATORS:
        for a in args:
            if a.startswith("of="):
                a = a[3:]
            elif a.startswith("-"):
                continue
            check_path(a, cwd, "shell " + cmd)
    elif cmd == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok") for a in args):
        for a in plain:
            if (protect_tests() and is_test_path(a.rstrip("/") + "/x")) or is_workflow_path(a):
                block("find with -delete/-exec on a test or workflow path")
    return cwd


def check_command(cmd, cwd, depth=0):
    if re.search(r"base64\s+(-d|--decode)|\bxxd\s+-r", cmd) and re.search(r"\|\s*(ba|z|da|k)?sh\b|\|\s*python", cmd):
        block("decoded payload piped into an interpreter is not allowed")
    if re.search(r"\b(python3?|node|perl|ruby|ba?sh)\b[^\n]*<<", cmd) and mentions_protected_name(cmd):
        block("heredoc script mentions test files or workflows")
    if depth == 0:
        COMMAND["text"] = cmd
    try:
        segs = split_segments(cmd)
    except ValueError as e:
        # Heredocs and unusual quoting often fail to parse. Block only when the text shows signs
        # of a protected target, so ordinary multi-line scripts still run.
        if looks_protected(cmd):
            block("could not parse shell command (%s)" % e)
        return
    cur = cwd
    for seg in segs:
        cur = check_segment(seg, cur, depth)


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
    if tool in SHELL_TOOLS:
        cmd = ti.get("command")
        if not isinstance(cmd, str):
            block("shell tool call without a command string")
        check_command(cmd, ti.get("cwd") or cwd)
        return
    if tool in READ_ONLY_TOOLS:
        return
    for k in PATH_KEYS:
        v = ti.get(k)
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, str):
                check_path(x, cwd, "tool " + tool)


if __name__ == "__main__":
    main()
