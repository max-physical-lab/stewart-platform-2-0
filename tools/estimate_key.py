"""The estimate's key: which runs are "the same command" (tools/estimate.py reads it). A command is keyed by its signature: wrappers
(uv run, nice, env), worker counts (-n), output flags (-q), redirections and repo paths (made relative) are not part of it; its family is
the fallback pool (every pytest file together, every `sh <script>` together)."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

try:
    from . import estimate_history as hist
except ImportError:  # run as a script (tools/ is sys.path[0]); imported as tools.estimate_key the relative import works
    import estimate_history as hist

ROOT = Path(__file__).resolve().parent.parent
WRAPPERS = frozenset({"uv", "run", "--frozen", "--no-sync", "--no-project", "nice", "env", "exec"})
UV_VALUE_OPTS = frozenset(
    {"--python", "--with", "--project", "--directory", "--group", "--extra", "--index"}
)  # uv's environment: what it runs in, not what runs
NOISE = frozenset({"-q", "-v", "-vv", "-s", "-x", "--no-header", "-rs", "-rfE", "-rfEs", "--no-warnings"})
PYTEST_NOISE_WITH_VALUE = frozenset(
    {"-n", "--numprocesses", "--dist", "-p", "-W", "--maxfail", "--durations"}
)  # workers, dist mode, plugins: not the work
PYTEST_ATTACHED = re.compile(
    r"-n(\d+|auto)|--(numprocesses|dist|maxfail|durations)=\S+"
)  # the attached forms of those: -n2, -nauto, --dist=load
OUTPUT_STYLE = re.compile(r"--(tb|color)=\S+")  # how a failure is printed, not how long it takes
PY_VALUE_OPTS = frozenset({"-W", "-X"})  # python's options that take a value, before -m
OPERATOR_CHARS = frozenset(
    "();<>|&"
)  # a word made of these alone is a shell operator: a compound runs more than one command
_JOINED_JOB = re.compile(
    r"sh -c ('[^']*'(?: '[^']*')+)"
)  # tools/felix-run.sh quotes every word of a job inside `sh -c`; the lane records the
# argv joined, so the wrapper's quotes are gone and the words keep theirs: `sh -c 'npm' 'run' '-s' 'test:changed'`. A positional argument is never
# quoted, so `sh -c 'echo x' /tmp/y` is a real script with its own key.


# ---- signature: which runs are "the same command" -------------------------------------------------------------------


_REDIRECT = re.compile(r"&?[<>]+[&|]?")  # a redirection operator: `>`, `>>`, `>&`, `&>`, `&>>`, `>|`, `<`, `<&`, `<<<`


def _quoted(cmd: str, i: int) -> tuple[str, int]:
    """The text of the character at i as the shell reads it, and the index of its last character: a '…' or "…" string (\\ escapes " \\ $ `
    in the second), a \\-escaped character, or the character itself. An unclosed quote runs to the end."""
    c, n = cmd[i], len(cmd)
    if c == "'":
        j = cmd.find("'", i + 1)
        j = n if j < 0 else j
        return cmd[i + 1 : j], j
    if c == '"':
        out, j = "", i + 1
        while j < n and cmd[j] != '"':
            if cmd[j] == "\\" and j + 1 < n and cmd[j + 1] == "\n":
                j += 2
                continue
            if cmd[j] == "\\" and j + 1 < n and cmd[j + 1] in '"\\$`':
                j += 1
            out, j = out + cmd[j], j + 1
        return out, j
    if c == "\\" and i + 1 < n:
        return cmd[i + 1], i + 1
    return c, i


def _words(cmd: str) -> list[tuple[str, bool, bool, bool]]:
    """(text, operator, glued, digits) per word of a shell command line, quotes read as the shell reads them: a run of unquoted `();<>|&` is
    an operator word of its own (`a&&b` is three words), a quoted one is data (`-k 'a>b'`, `'>'`); `glued`: the word starts right after
    another (no blank between); `digits`: written as unquoted ASCII digits (what the shell takes as an fd before `>`). \\ and a newline
    continue the line. An unclosed quote runs to the end."""
    out: list[tuple[str, bool, bool, bool]] = []
    cur, op, start, i, n = "", False, -1, 0, len(cmd)

    def flush() -> None:
        nonlocal cur, op, start
        if start >= 0:
            raw = cmd[start:i]
            out.append((cur, op, start > 0 and not cmd[start - 1].isspace(), raw.isascii() and raw.isdigit()))
        cur, op, start = "", False, -1

    while i < n:
        c = cmd[i]
        if c == "\\" and cmd[i + 1 : i + 2] == "\n":
            i += 2
            continue
        if c.isspace():
            flush()
        elif c in OPERATOR_CHARS:
            if start >= 0 and not op:
                flush()
            if start < 0:
                start, op = i, True
            cur += c
        else:
            if op:
                flush()
            if start < 0:
                start = i
            text, i = _quoted(cmd, i)
            cur += text
        i += 1
    flush()
    return out


def _tokens(cmd: str) -> list[str]:
    """The words of a command line, its redirections dropped: an unquoted redirection operator, the word it sends to, and an fd written
    against it (`2>`). Where the output goes is not what runs, and its characters would otherwise read as a compound's operators (`> log
    2>&1` took a pytest file out of its pool, #318 review r3). A shell operator is a word of its own, so a compound shows as one."""
    ws, out, skip, kept = _words(cmd), [], False, False  # kept: the word before was appended
    for k, (t, op, glued, _) in enumerate(ws):
        if skip:
            skip, kept = False, False
        elif op and _REDIRECT.fullmatch(t):
            if glued and kept and ws[k - 1][3]:
                out.pop()  # its fd
            skip, kept = k + 1 < len(ws) and not ws[k + 1][1], False
        else:
            out.append(t)
            kept = True
    return out


TIMEOUT_LOCKF_VALUE_OPTS = {
    "timeout": frozenset({"-k", "-s"}),
    "lockf": frozenset({"-t"}),
}  # the options that take a value, per wrapper


def _past_timeout_or_lockf(toks: list[str]) -> list[str] | None:
    """`timeout [-k D] [-s SIG] [flags] DURATION CMD…` and `lockf [-ksn] [-t SECS] FILE CMD…`: the words after the duration or the lock
    file, which are no part of the command (#321). None when the words do not start with either."""
    if len(toks) < 2 or toks[0] not in TIMEOUT_LOCKF_VALUE_OPTS:
        return None
    value_opts, i = TIMEOUT_LOCKF_VALUE_OPTS[toks[0]], 1
    while i < len(toks) and toks[i].startswith("-"):
        i += 2 if toks[i] in value_opts else 1
    return toks[i + 1 :]


def _strip_wrappers(toks: list[str]) -> list[str]:
    while toks:
        t = toks[0]
        if t in WRAPPERS or re.match(r"[A-Za-z_]\w*=", t):  # (NAME="a b" is one word: a space in its value is data)
            toks = toks[1:]
        elif t in UV_VALUE_OPTS and len(toks) > 1:  # uv run --python 3.13 --with X
            toks = toks[2:]
        elif "=" in t and t.split("=", 1)[0] in UV_VALUE_OPTS:  # --python=3.13
            toks = toks[1:]
        elif t == "-n" and len(toks) > 1 and toks[1].isdigit():  # nice -n 10
            toks = toks[2:]
        elif re.fullmatch(r"-n\d+", t):  # nice -n5
            toks = toks[1:]
        elif (head := _past_timeout_or_lockf(toks)) is not None:
            toks = head
        else:
            break
    return toks


def _pytest_at(toks: list[str]) -> int | None:
    """Where the pytest word is: 0 for `pytest …`, after `-m` for `python [options] -m pytest …`; None for any other command."""
    if not toks:
        return None
    if os.path.basename(toks[0]) == "pytest":  # /usr/bin/pytest, .venv/bin/pytest
        return 0
    if not re.fullmatch(r"python[\d.]*", os.path.basename(toks[0])):
        return None
    i = 1
    while i < len(toks) and toks[i].startswith("-"):
        if toks[i] == "-m":
            return i + 1 if toks[i + 1 : i + 2] == ["pytest"] else None
        if toks[i] == "-c":  # a script given inline: not pytest
            return None
        i += 2 if toks[i] in PY_VALUE_OPTS else 1
    return None


def _drop_noise(toks: list[str], pytest: bool) -> list[str]:
    out: list[str] = []
    skip = False
    for i, t in enumerate(toks):
        if skip:
            skip = False
        elif t in NOISE or OUTPUT_STYLE.fullmatch(t) or t == "":
            continue
        elif pytest and PYTEST_ATTACHED.fullmatch(t):
            continue
        elif (pytest and t in PYTEST_NOISE_WITH_VALUE) or (
            t == "-m" and i + 1 < len(toks) and toks[i + 1] == ""
        ):  # -m '' selects nothing
            skip = True
        else:
            out.append(t)
    return out


def _unwrap(toks: list[str]) -> list[str]:
    """`sh -c '<script>'` keys as the command text `<script>`: tools/stages.py records a stage's command text and runs it as `sh -c`, and
    felix's record of that job wraps the text in `sh -c` again, so the two share one history."""
    if len(toks) != 3 or toks[:2] != ["sh", "-c"]:
        return toks
    return _tokens(toks[2])


def _joined_job(cmd: str) -> list[str] | None:
    """A felix job's argv, decoded from its joined record: `sh -c 'w1' 'w2' …`, the wrapper's quotes gone and each word keeping its own
    (tools/felix-run.sh), or that record shell-quoted once more. The words are the argv, a shell operator in one included: no shell reads
    a joined word. None for any other command."""
    s = cmd.strip()
    m = _JOINED_JOB.fullmatch(s)
    if m is None:
        toks = _tokens(s)
        if len(toks) == 3 and toks[:2] == ["sh", "-c"]:
            m = _JOINED_JOB.fullmatch("sh -c " + toks[2])
    return None if m is None else shlex.split(m[1])


def _relative(t: str) -> str:
    for base in (
        f"{ROOT}/",
        f"{hist.root()}/",
    ):  # this checkout first: a worktree sits inside the main checkout's directory
        if t.startswith(
            base
        ):  # before the temp rule: a Linux node's run checkout is itself /tmp/sp2-run-<sha>-<pid> (#757)
            return t[len(base) :]
    if "/private/var/" in t or "/var/folders/" in t or t.startswith("/tmp/"):
        return "<tmp>"
    return t


def signature(cmd: str) -> str:
    """The command as the estimate keys it. Every spelling of a pytest run is one command: `pytest <args>`."""
    toks = _strip_wrappers(_unwrap(_joined_job(cmd) or _tokens(cmd)))
    if (
        toks[:1] == ["sh"] and os.path.basename(toks[1] if len(toks) > 1 else "") == "pytest-run.sh"
    ):  # the repo's pytest runner: its key
        return " ".join(
            _relative(t) for t in [*toks[:2], *_drop_noise(toks[2:], True)]
        )  # stays its own, its workers (-n) are not in it
    at = _pytest_at(toks)
    if at is not None:
        toks = ["pytest", *toks[at + 1 :]]
    out = _drop_noise(toks, at is not None)
    script = _script(out)
    return " ".join(t if i == script else _relative(t) for i, t in enumerate(out))


def _script(toks: list[str]) -> int | None:
    """Where the script a python or shell line runs is, when it is a scratch file: two of them are two commands, not one `<tmp>` (#39)."""
    if not toks or not re.fullmatch(r"(python[\d.]*|sh|bash)", os.path.basename(toks[0])):
        return None
    i = next((i for i, t in enumerate(toks[1:], 1) if not t.startswith("-")), None)
    return i if i is not None and _relative(toks[i]) == "<tmp>" else None


def family(sig: str) -> str:
    """The kind of command a signature belongs to, for the fallback: every pytest file together, every pytest suite together, every
    `sh <script>` together (main's rule). A compound runs several commands at once and a python script run with options has only its
    own history (`python -I` would pool every script that interpreter runs)."""
    toks = sig.split()
    if any(set(t) <= OPERATOR_CHARS for t in toks):  # a compound: its kind is its own text, not its first command's
        return sig
    if toks[:1] == ["pytest"]:
        return "pytest:file" if any(t.endswith(".py") or "::" in t for t in toks[1:]) else "pytest:suite"
    if toks[:2] == ["npm", "run"]:  # each script is its own kind: `npm run delivery` is not `npm run build`
        return sig
    if "-c" in toks[:3]:  # an inline script: its kind says nothing about its length, so it has only its own history
        return sig
    if (
        toks[:1] == ["python"] and len(toks) > 1 and toks[1].startswith("-") and toks[1] != "-m"
    ):  # python -I <script>: a script
        return sig
    return " ".join(toks[: 3 if toks[1:2] == ["-m"] else 2])
