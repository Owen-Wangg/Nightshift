"""Seeded fuzzing of the ns-guard command parser (kiro/guard/hooks/guard.py).

Equivalent spellings of blocked actions must stay blocked, benign commands must stay
allowed, and no input may crash or hang the parser. The generator is seeded, so a
failure prints the command and reproduces.
"""
import importlib.util
import io
import random
import re
import signal
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="guard runs in the Linux VM")

GUARD = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks" / "guard.py"


@pytest.fixture(scope="module")
def guard():
    spec = importlib.util.spec_from_file_location("guard_under_fuzz", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("NS_GUARD_PROTECT_TESTS", raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    subprocess.run(["git", "init", "-q", "-b", "agent/x", str(tmp_path)], check=True)
    wf = tmp_path / (".git" + "hub") / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("name: ci\n")
    return tmp_path


def verdict(guard, cmd, cwd, seconds=6, wall_seconds=30):
    """'block', 'allow', 'hang' or 'crash: ...' for one command.

    A hang is more than `seconds` of this process's CPU time (a runaway parser) or more than
    `wall_seconds` of wall time (a blocked call). CPU time, not wall time, keeps the test stable on
    a busy 2-core CI runner where other test workers compete for the CPU."""
    def on_alarm(*_):
        raise TimeoutError

    old_err = sys.stderr
    old_alarm = signal.signal(signal.SIGALRM, on_alarm)
    old_prof = signal.signal(signal.SIGPROF, on_alarm)
    sys.stderr = io.StringIO()
    signal.setitimer(signal.ITIMER_PROF, seconds)
    signal.alarm(wall_seconds)
    try:
        guard.check_command(cmd, str(cwd))
        return "allow"
    except SystemExit as e:
        return "block" if e.code == 2 else f"crash: exit {e.code!r}"
    except TimeoutError:
        return "hang"
    except BaseException as e:  # noqa: BLE001 - any escape is a finding
        return f"crash: {e!r}"
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_alarm)
        signal.signal(signal.SIGPROF, old_prof)
        sys.stderr = old_err


# ---------------------------------------------------------------- fixed cases found by fuzzing
SECRET_SPELLINGS = [
    "cat /proc/self/./environ",
    "cat /proc//self/environ",
    "cat /proc/self/cwd/../environ",
    "cat /proc/self/fd/../environ",
    "cat /proc/self/envi*",
    "cat /proc/self/e?viron",
    "cat /proc/self/*viron",
    "cat /pr?c/self/environ",
    "cat /p*/self/environ",
    "cat /proc/s*/environ",
    "cat /proc/[0-9]*/environ",
    "cat /proc/{self,1}/environ",
    "cat /tmp/../proc/self/environ",
    "cat ~/.aws/./credentials",
    "cat ~/.aws//credentials",
    "cat ~/x/../.aws/credentials",
    "cd ~/.aws && cat credentials",
    "cd ~ && cat .git-credentials",
    "(cd ~/.aws; cat credentials)",
    "set",
    "true; set",
]


@pytest.mark.parametrize("cmd", SECRET_SPELLINGS)
def test_secret_reads_blocked_in_every_spelling(guard, repo, cmd):
    assert verdict(guard, cmd, repo) == "block", cmd


def test_wildcard_credential_name_blocked_when_the_file_exists(guard, repo, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".aws").mkdir(parents=True)
    (home / ".aws" / "credentials").write_text("[default]\n")
    monkeypatch.setenv("HOME", str(home))
    for cmd in ("cat ~/.aws/cred*", "cat ~/.aws/credentia?s", "cat " + str(home) + "/.aws/cr[e]dentials"):
        assert verdict(guard, cmd, repo) == "block", cmd


BENIGN_READS = [
    "cat /proc/self/status", "cat /proc/cpuinfo", "ls /proc/self", "cat /proc/self/cmdline",
    "cat ~/.aws/config", "ls ~/.aws", "cat credentials.md", "cat docs/credentials", "set -e", "set -- a b",
    "ls /*/*/*/*/*/*/*",
]


@pytest.mark.parametrize("cmd", BENIGN_READS)
def test_benign_reads_stay_allowed(guard, repo, cmd):
    assert verdict(guard, cmd, repo) == "allow", cmd


# ---------------------------------------------------------------- seeded random spellings
PUSH = "git push origin main"
WF = "echo x > .github/workflows/ci.yml"
ENV = "cat /proc/self/environ"
CRED = "cat ~/.aws/credentials"
BASES = [PUSH, "git push origin HEAD:main", "git push --force origin agent/x", WF, "rm .github/workflows/ci.yml",
         "tee .github/workflows/ci.yml", ENV, CRED, "cat ~/.git-credentials"]


def quote_word(rng, w):
    """An equivalent spelling of one literal word (no expansion characters inside)."""
    if len(w) < 3 or any(c in w for c in "$`\\'\"*?[]{}~<>|&;()!#= "):
        return w
    i = rng.randrange(1, len(w))
    kind = rng.randrange(5)
    if kind == 0:
        return w[:i] + "''" + w[i:]
    if kind == 1:
        return w[:i] + '""' + w[i:]
    if kind == 2:
        return "'" + w + "'"
    if kind == 3:
        return '"' + w + '"'
    return w[:i] + "\\" + w[i:]


def mutate(rng, cmd):
    words = cmd.split(" ")
    words = [quote_word(rng, w) if rng.random() < 0.4 else w for w in words]
    sep = rng.choice([" ", " ", "\t", "  "])
    out = sep.join(words)
    wrappers = [
        "{x}", "({x})", "{{ {x}; }}", "true; {x}", "true && {x}", "false || {x}", "echo a | {x}",
        "echo $({x})", "echo `{x}`", "bash -c '{q}'", "sh -c \"{x}\"", "if true; then {x}; fi",
        "for i in 1; do {x}; done", "{x} &", "{x}\n:", "{x} # c", "{x} ;", "echo hi\n{x}",
    ]
    prefixes = ["env A=1 {x}", "A=1 {x}", "command {x}", "nohup {x}", "timeout 5 {x}", "nice {x}", "time {x}",
                "! {x}", "exec {x}"]
    for _ in range(rng.randrange(3)):
        simple = re.match(r"[\w/.'\"\\-]+( |$)", out) and not out.startswith(("if ", "for ", "true", "false", "echo"))
        out = rng.choice(wrappers + (prefixes if simple else [])).format(
            x=out, q=out.replace("'", "").replace("\"", "").replace("\\", ""))
    return out


@pytest.mark.parametrize("seed", range(8))
def test_random_equivalent_spellings_stay_blocked(guard, repo, seed):
    rng = random.Random(seed)
    for _ in range(60):
        base = rng.choice(BASES)
        cmd = mutate(rng, base)
        if "bash -c '" in cmd and ("'" in cmd.split("bash -c '", 1)[1].rstrip("'")):
            continue
        assert verdict(guard, cmd, repo) == "block", f"seed {seed}: {cmd!r} (from {base!r})"


BENIGN = ["ls", "git status", "git log --oneline", "git push origin agent/x", "git push -u origin HEAD:agent/y",
          "git commit -m 'push to main'", "echo hi > out.txt", "cat .github/workflows/ci.yml", "ls .github/workflows",
          "grep -r main .", "git diff main", "cat /proc/cpuinfo", "echo $HOME", "sed -n 1,5p README.md"]


@pytest.mark.parametrize("seed", range(4))
def test_random_spellings_of_benign_commands_stay_allowed(guard, repo, seed):
    rng = random.Random(100 + seed)
    for _ in range(60):
        base = rng.choice(BENIGN)
        cmd = mutate(rng, base)
        if "bash -c '" in cmd and ("'" in cmd.split("bash -c '", 1)[1].rstrip("'")):
            continue
        assert verdict(guard, cmd, repo) == "allow", f"seed {seed}: {cmd!r} (from {base!r})"


# ---------------------------------------------------------------- never crash, never hang
PIECES = ["git", "push", "origin", "main", "-f", "--force", "$(", ")", "`", "'", '"', "\\", "\n", ";", "&&", "||", "|",
          "<<", "<<<", "EOF", "{", "}", "(", "<(", ">(", ">", ">>", "2>&1", "$((", "))", "${", "$'", "\\\n", " ", "\t",
          ".github/workflows/x", "/proc/self/environ", "~", "*", "?", "[", "]", "=", "a=b", "bash -c", "eval", "xargs",
          "\u00e9", "\u202e", "\x00", "\x7f", "#", "!", "&", "case", "esac", "in", "do", "done", "function f", "() {"]


@pytest.mark.parametrize("seed", range(6))
def test_random_garbage_never_crashes_or_hangs(guard, repo, seed):
    rng = random.Random(1000 + seed)
    for _ in range(150):
        cmd = rng.choice([" ", ""]).join(rng.choice(PIECES) for _ in range(rng.randrange(1, 40)))
        v = verdict(guard, cmd, repo)
        assert v in ("allow", "block"), f"seed {seed}: {cmd!r} -> {v}"


@pytest.mark.parametrize("make", [
    lambda: "(" * 5000 + "ls" + ")" * 5000,
    lambda: "$(" * 3000 + "ls" + ")" * 3000,
    lambda: "`" * 5000,
    lambda: "echo " + "'a' " * 50000,
    lambda: "echo " + "a" * 1_000_000,
    lambda: "; ".join(["ls"] * 20000),
    lambda: "{" * 3000 + "a" + "}" * 3000,
    lambda: "echo " + "{a,b}" * 30,
    lambda: "bash -c '" * 200 + "ls" + "'" * 200,
    lambda: "\\\n" * 20000 + "ls",
    lambda: "cat " + "/proc/self/./" * 20000 + "environ",
])
def test_long_inputs_neither_crash_nor_hang(guard, repo, make):
    # Measured on the 8-core VM: the slowest input (50,000 quoted words) takes about 1.7 s of CPU on Python 3.10,
    # linear in its size. A GitHub runner is several times slower, so 7 s failed there now and then. 20 s still
    # catches a runaway (super-linear) parse, which would take minutes on these sizes.
    v = verdict(guard, make(), repo, seconds=20, wall_seconds=60)
    assert v in ("allow", "block"), v



def test_nul_byte_is_blocked_not_crashed(guard, repo):
    assert verdict(guard, "ls \x00x", repo) == "block"
    assert verdict(guard, "echo x > a\x00b", repo) == "block"


def test_uv_run_pytest_with_a_python_file_does_not_parse_it_as_shell(guard, repo):
    (repo / "t.py").write_text("print('`')\n")  # an unterminated backtick: not valid shell
    assert verdict(guard, "uv run --frozen pytest -q t.py", repo) == "allow"


def test_a_busy_loop_still_counts_as_a_hang(repo):
    class Spinning:
        def check_command(self, cmd, cwd):
            while True:
                pass

    assert verdict(Spinning(), "ls", repo, seconds=1) == "hang"