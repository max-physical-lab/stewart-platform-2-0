"""How long a command will take, and why: one line before it runs, from the run history (tools/estimate_history.py).

  est. ~12 min (p90 18, 9 runs on felix)        the usual case
  est. ~12 min (p90 18, 2 runs on felix, rough) fewer than 3 runs here: the estimate says so
  no history for `pytest <file>` on oscar yet; this run sets it

A command's estimate reads its last 30 successful runs on this Mac (median; p90 is nearest-rank over the same runs). A
command is keyed by its signature: wrappers (uv run, nice, env), worker counts (-n), output flags (-q) and repo paths
(made relative) are not part of it. With fewer than 3 runs of it here, the estimate falls back to the same command on the
other Mac, then to its family (every `pytest <file>` together), and the line names the basis.

CLI (`--` ends the options; the command follows it):
  estimate.py line [--machine M] -- CMD…   the line for CMD
  estimate.py show                         each signature: machine, runs, median, p90
  estimate.py backtest                     measured accuracy: each run predicted from the runs before it
  estimate.py backfill | pull              history from existing stage records / from the other Mac
  estimate.py queue --dir LANE_DIR         wait estimate from the lane's running jobs
  estimate.py deploy --svc S [--assets]    deploy time from ~/sp2-state/deploy.log (+ the assets build)
"""

from __future__ import annotations

import argparse
import calendar
import json
import math
import os
import re
import shlex
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

try:
    from . import estimate_history as hist
except ImportError:  # run as a script (tools/ is sys.path[0]); imported as tools.estimate the relative import works
    import estimate_history as hist

T = TypeVar("T")
TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
SAMPLES = 30  # an estimate reads at most this many of the newest successful runs
MIN_N = 3  # fewer runs of a command on this Mac than this: the line says "rough"
WRAPPERS = frozenset({"uv", "run", "--frozen", "--no-sync", "--no-project", "nice", "env", "exec"})
UV_VALUE_OPTS = frozenset({"--python", "--with", "--project", "--directory", "--group", "--extra", "--index"})  # uv's environment: what it runs in, not what runs
NOISE = frozenset({"-q", "-v", "-vv", "-s", "-x", "--no-header", "-rs", "-rfE", "-rfEs", "--no-warnings"})
PYTEST_NOISE_WITH_VALUE = frozenset({"-n", "--numprocesses", "--dist", "-p", "-W", "--maxfail", "--durations"})  # workers, dist mode, plugins: not the work
PYTEST_ATTACHED = re.compile(r"-n(\d+|auto)|--(numprocesses|dist|maxfail|durations)=\S+")  # the attached forms of those: -n2, -nauto, --dist=load
PY_VALUE_OPTS = frozenset({"-W", "-X"})  # python's options that take a value, before -m
OPERATOR_CHARS = frozenset("();<>|&")  # a word made of these alone is a shell operator: a compound runs more than one command
_JOINED_JOB = re.compile(r"sh -c ('[^']*'(?: '[^']*')+)")  # tools/felix-run.sh quotes every word of a job inside `sh -c`; the lane records the
# argv joined, so the wrapper's quotes are gone and the words keep theirs: `sh -c 'npm' 'run' '-s' 'test:changed'`. A positional argument is never
# quoted, so `sh -c 'echo x' /tmp/y` is a real script with its own key.


# ---- signature: which runs are "the same command" -------------------------------------------------------------------


# a redirection operator word (shlex with punctuation_chars: `>`, `>>`, `>&`, `&>`, `&>>`, `>|`, `<`, `<&`, `<<<`): it and its target are
# dropped, as is an fd written against it (`2>`); where the output goes is not what runs, and its characters would otherwise read as a
# compound's operators (`pytest tests/a.py > log 2>&1` left the pytest:file pool, #318 review r3). On the lexer's words, not the text:
# a quoted `>` is data (`-k 'a>b'`)
_REDIRECT_OP = re.compile(r"&?[<>]+[&|]?")
_FD = re.compile(r"(?<=\s)\d+(?=[<>])")  # an fd against its operator: `2>&1`, not `-n 2 > log`


def _tokens(cmd: str) -> list[str]:
    """The words of a command line, its redirections dropped. A shell operator is a word of its own (`a&&b` is three), so a compound shows
    as one."""
    try:
        lex = shlex.shlex(_FD.sub("", cmd), posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""  # (as shlex.split: a '#' is a word, not a comment)
        toks = list(lex)
    except ValueError:
        return cmd.split()
    out: list[str] = []
    skip = False
    for t in toks:
        if skip:
            skip = False
        elif _REDIRECT_OP.fullmatch(t):
            skip = True
        else:
            out.append(t)
    return out


def _strip_wrappers(toks: list[str]) -> list[str]:
    while toks:
        t = toks[0]
        if t in WRAPPERS or re.match(r"[A-Za-z_]\w*=", t):  # (shlex has unquoted NAME="a b" to one word: a space in its value is data)
            toks = toks[1:]
        elif t in UV_VALUE_OPTS and len(toks) > 1:  # uv run --python 3.13 --with X
            toks = toks[2:]
        elif "=" in t and t.split("=", 1)[0] in UV_VALUE_OPTS:  # --python=3.13
            toks = toks[1:]
        elif t == "-n" and len(toks) > 1 and toks[1].isdigit():  # nice -n 10
            toks = toks[2:]
        elif re.fullmatch(r"-n\d+", t):  # nice -n5
            toks = toks[1:]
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
        elif t in NOISE or t == "":
            continue
        elif pytest and PYTEST_ATTACHED.fullmatch(t):
            continue
        elif (pytest and t in PYTEST_NOISE_WITH_VALUE) or (t == "-m" and i + 1 < len(toks) and toks[i + 1] == ""):  # -m '' selects nothing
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
    if "/private/var/" in t or "/var/folders/" in t or t.startswith("/tmp/"):
        return "<tmp>"
    for base in (f"{ROOT}/", f"{hist.root()}/"):  # this checkout first: a worktree sits inside the main checkout's directory
        if t.startswith(base):
            return t[len(base) :]
    return t


def signature(cmd: str) -> str:
    """The command as the estimate keys it. Every spelling of a pytest run is one command: `pytest <args>`."""
    toks = _strip_wrappers(_unwrap(_joined_job(cmd) or _tokens(cmd)))
    if toks[:1] == ["sh"] and os.path.basename(toks[1] if len(toks) > 1 else "") == "pytest-run.sh":  # the repo's pytest runner: its key
        return " ".join(_relative(t) for t in [*toks[:2], *_drop_noise(toks[2:], True)])  # stays its own, its workers (-n) are not in it
    at = _pytest_at(toks)
    if at is not None:
        toks = ["pytest", *toks[at + 1 :]]
    return " ".join(_relative(t) for t in _drop_noise(toks, at is not None))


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
    if toks[:1] == ["python"] and len(toks) > 1 and toks[1].startswith("-") and toks[1] != "-m":  # python -I <script>: a script
        return sig
    return " ".join(toks[: 3 if toks[1:2] == ["-m"] else 2])


# ---- statistics -----------------------------------------------------------------------------------------------------


def _half_up(x: float) -> int:
    return math.floor(x + 0.5)  # round() and :.0f round halves to even: 2.5 min would read "2 min"


def fmt(s: float) -> str:
    if s < 90:
        return f"{_half_up(s)} s"
    m = _half_up(s / 60)  # rounded before the unit is chosen: 3575 s is an hour, not "60 min"
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def p90(vals: list[float]) -> float:
    s = sorted(vals)
    return s[max(0, math.ceil(0.9 * len(s)) - 1)]  # nearest rank


def _ok_runs(runs: list[dict]) -> list[dict]:
    """The successful runs (rc 0, a real duration), each with its signature, oldest first."""
    ok = [dict(r, sig=signature(r["cmd"])) for r in runs if r.get("rc") == 0 and r["elapsed_s"] > 0]
    ok.sort(key=lambda r: r.get("started", 0.0))
    return ok


def _slots(run: dict) -> int | None:
    """The lane slots a run held (2 per GB, tools/lane.sh); None outside a lane."""
    lane = run.get("lane")
    return int(round(float(lane.split()[0]) * 2)) if lane else None


@dataclass(frozen=True)
class Est:
    median: float
    p90: float
    n: int  # the runs read (at most SAMPLES)
    machine: str  # where they ran ("oscar+felix" when both)
    basis: str  # "exact": this command; "family": its kind
    here: int  # runs of this exact command on this Mac


def _est(xs: list[dict], basis: str, here: int) -> Est:
    xs = xs[-SAMPLES:]
    vals = [r["elapsed_s"] for r in xs]
    machines = "+".join(sorted({r["machine"] for r in xs}))
    return Est(statistics.median(vals), p90(vals), len(vals), machines, basis, here)


def estimate(cmd: str, machine: str | None = None, runs: list[dict] | None = None) -> Est | None:
    me = machine or hist.machine()
    sig = signature(cmd)
    fam = family(sig)
    ok = _ok_runs(hist.load() if runs is None else runs)
    exact = [r for r in ok if r["sig"] == sig]
    kin = [r for r in ok if family(r["sig"]) == fam]
    tiers = [([r for r in exact if r["machine"] == me], "exact"), (exact, "exact"), ([r for r in kin if r["machine"] == me], "family"), (kin, "family")]
    here = len(tiers[0][0])
    for xs, basis in tiers:  # the first tier with enough runs
        if len(xs) >= MIN_N:
            return _est(xs, basis, here)
    for xs, basis in tiers:  # else the first with any run at all, marked rough
        if xs:
            return _est(xs, basis, here)
    return None


def line(cmd: str, machine: str | None = None, runs: list[dict] | None = None) -> str:
    """The one-line estimate printed before `cmd` runs. Starts the background pull of the other Mac's history when stale.
    Never raises: a broken estimate says so in its line and the command runs anyway."""
    try:
        hist.pull_in_background()
        me = machine or hist.machine()
        e = estimate(cmd, me, runs)
        if e is None:
            return f"no history for `{signature(cmd)}` on {me} yet; this run sets it"
        where = f"{e.n} runs{' of this kind' if e.basis == 'family' else ''} on {e.machine}"
        if e.here == 0 and e.machine != me:
            where += f", none on {me} yet"
        rough = ", rough" if e.n < MIN_N else ""
        return f"est. ~{fmt(e.median)} (p90 {fmt(e.p90)}, {where}{rough})"
    except Exception as err:  # noqa: BLE001 — advisory output: it must not stop the command it describes
        return f"est. unavailable ({type(err).__name__}: {err})"


def progress(cmd: str, elapsed_s: float, machine: str | None = None, runs: list[dict] | None = None) -> str:
    """A running command against its estimate: how far along, and whether it is past anything recent (slow, not necessarily stuck)."""
    e = estimate(cmd, machine, runs)
    if e is None:
        return f"running {fmt(elapsed_s)} (no estimate yet)"
    if elapsed_s > e.p90:
        return f"running {fmt(elapsed_s)}: past the p90 of {fmt(e.p90)} (est ~{fmt(e.median)}); slower than nearly every recent run, check the log and the CPU before calling it stuck"
    return f"running {fmt(elapsed_s)} of ~{fmt(e.median)} (p90 {fmt(e.p90)}): ~{fmt(max(0.0, e.median - elapsed_s))} left"


def pipeline_line(name: str, cmds: list[str], machine: str | None = None, runs: list[dict] | None = None) -> str:
    """The total of a pipeline: the sum of its stages' medians (a stage with no history is named, not guessed)."""
    try:
        me = machine or hist.machine()
        ok = _ok_runs(hist.load() if runs is None else runs)
        known = [e for e in (estimate(c, me, ok) for c in cmds) if e is not None]
        if not known:
            return f"[{name}] est.: no history for its {len(cmds)} stages on {me} yet"
        missing = len(cmds) - len(known)
        tail = f"; {missing} with no history not counted" if missing else ""
        return f"[{name}] est. ~{fmt(sum(e.median for e in known))} for {len(cmds)} stages{tail}"
    except Exception as err:  # noqa: BLE001 — advisory output, as in line()
        return f"[{name}] est. unavailable ({type(err).__name__}: {err})"


# ---- the lane and the deploy ----------------------------------------------------------------------------------------


def _holders(jobs: Path) -> list[tuple[int, float]]:
    """(slots, admitted epoch) per job the lane runs; tools/lane-mem.sh writes "<slots> <admitted> <start>" per pid."""
    if not jobs.is_dir():
        return []
    out: list[tuple[int, float]] = []
    for f in jobs.iterdir():
        if f.name.startswith("."):
            continue
        try:
            slots, admitted = f.read_text().split()[:2]
            out.append((int(slots), float(admitted)))
        except (OSError, ValueError):
            continue
    return out


def queue_line(lane_dir: str, machine: str | None = None, runs: list[dict] | None = None) -> str:
    """The wait while the lane is full: until the first holder is expected to end, from its size's typical run."""
    holders = _holders(Path(lane_dir) / "jobs")
    if not holders:
        return "queue: no job holds the lane's slots (any wait is memory: the lane's line says which)"
    me = machine or hist.machine()
    ok = _ok_runs(hist.load() if runs is None else runs)
    now = time.time()
    rows: list[tuple[float, int, float, float]] = []
    for slots, admitted in holders:
        same = [r["elapsed_s"] for r in ok if _slots(r) == slots]
        here = [r["elapsed_s"] for r in ok if _slots(r) == slots and r["machine"] == me]
        xs = (here if len(here) >= MIN_N else same)[-SAMPLES:]
        if xs:
            age, typical = now - admitted, statistics.median(xs)
            rows.append((max(0.0, typical - age), slots, age, typical))
    if not rows:
        return f"queue: {len(holders)} job(s) hold the lane; no history for their size yet"
    rem, slots, age, typical = min(rows)
    return f"queue: est. ~{fmt(rem)} until the first holder ends ({slots} slots, running {fmt(age)}, typically ~{fmt(typical)})"


def _epoch(utc: str) -> float:
    return float(calendar.timegm(time.strptime(utc, "%Y-%m-%dT%H:%M:%SZ")))


def deploy_runs(log: Path) -> list[dict]:
    """One dict per deploy in ~/sp2-state/deploy.log (JSONL; a `staged` line starts one): svc, t0, t1 (its last line), end phase, phases."""
    runs: list[dict] = []
    if not log.exists():
        return runs
    cur: dict | None = None
    for raw in log.read_text().splitlines():
        try:
            r = json.loads(raw)
            if r.get("phase") == "staged":
                cur = {"svc": r.get("svc"), "t0": _epoch(r["utc"]), "phases": []}
                runs.append(cur)
            if cur is not None:
                cur["phases"].append(r.get("phase"))
                cur.update(t1=_epoch(r["utc"]), end=r.get("phase"))
        except (ValueError, KeyError, TypeError):
            continue
    return runs


def deploy_lines(svc: str, assets: bool, log: Path | None = None) -> list[str]:
    """The deploy's time from the deploys that went live with the same service on this Mac; with --assets also the build."""
    log = log or Path(os.environ.get("SP2_STATE_DIR") or Path.home() / "sp2-state") / "deploy.log"
    walls = [d["t1"] - d["t0"] for d in deploy_runs(log) if d.get("svc") == svc and d.get("end") == "live" and "building" not in d["phases"] and "t1" in d][-SAMPLES:]
    out = (
        [f"deploy[{svc}] est. ~{fmt(statistics.median(walls))} (p90 {fmt(p90(walls))}, {len(walls)} deploys on {hist.machine()})"]
        if walls
        else [f"deploy[{svc}] no history on {hist.machine()} yet; this deploy sets it"]
    )
    if assets:
        import stages  # tools/stages.py: PIPELINES["assets"] is the build's stage list

        out.append(pipeline_line("assets build", stages.PIPELINES["assets"]))
    return out


# ---- accuracy and the table -----------------------------------------------------------------------------------------


def backtest_report(runs: list[dict] | None = None) -> str:
    """Every run predicted from the up-to-30 successful runs of its command before it (needs MIN_N before). The accuracy we measure."""
    ok = _ok_runs(hist.load() if runs is None else runs)
    series: dict[tuple[str, str], list[dict]] = {}
    for r in ok:
        series.setdefault((r["machine"], r["sig"]), []).append(r)
    errs: list[float] = []
    cover = wide = 0
    for xs in series.values():
        for i in range(MIN_N, len(xs)):
            prev = [r["elapsed_s"] for r in xs[max(0, i - SAMPLES) : i]]
            act, pred = xs[i]["elapsed_s"], statistics.median(prev)
            errs.append(abs(pred - act) / act)
            cover += act <= p90(prev)
            wide += pred / 2 <= act <= 2 * pred
    if not errs:
        return "backtest: not enough runs yet (needs 4+ of one command on one machine)"
    errs.sort()
    n = len(errs)
    return (
        f"backtest: {n} predictions over {len(series)} command-machine series; median |error| {100 * statistics.median(errs):.0f}%, "
        f"p90 |error| {100 * errs[math.ceil(0.9 * n) - 1]:.0f}%; within 2x of the actual {100 * wide / n:.0f}%; "
        f"actual at or under the prior p90 {100 * cover / n:.0f}%"
    )


def show_table(runs: list[dict] | None = None, limit: int = 40) -> str:
    ok = _ok_runs(hist.load() if runs is None else runs)
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in ok:
        groups.setdefault((r["machine"], r["sig"]), []).append(r)
    out = [f"{'machine':8} {'runs':>5} {'median':>9} {'p90':>9}  command"]
    for (mach, sig), xs in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:limit]:
        vals = [r["elapsed_s"] for r in xs][-SAMPLES:]
        out.append(f"{mach:8} {len(vals):>5} {fmt(statistics.median(vals)):>9} {fmt(p90(vals)):>9}  {sig}")
    return "\n".join(out)


# ---- for Python commands: the line, the timing, the record ----------------------------------------------------------


def _record(cmd: str, t0: float, rc: int, lane: str | None = None) -> None:
    try:
        hist.record(cmd, t0, time.time() - t0, rc, lane)
    except OSError:
        pass  # a full disk costs the history of this run, never the command


def timed(cmd: str, fn: Callable[[], T]) -> T:
    """Print the estimate for `cmd`, run `fn`, record the run (rc 1 when it raises)."""
    print(f"{cmd}: {line(cmd)}", file=sys.stderr, flush=True)
    t0, rc = time.time(), 0
    try:
        return fn()
    except BaseException:
        rc = 1
        raise
    finally:
        _record(cmd, t0, rc)


def pytest_header(args: list[str]) -> str:
    return f"estimate: {line(shlex.join(['pytest', *args]))}"


def pytest_finished(args: list[str], t0: float, rc: int) -> None:
    _record(shlex.join(["pytest", *args]), t0, rc)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1 :]
    ap = argparse.ArgumentParser(prog="estimate.py", description="time estimates from the run history")
    ap.add_argument("verb", choices=("line", "show", "backtest", "backfill", "pull", "queue", "deploy"))
    ap.add_argument("--machine")
    ap.add_argument("--dir", help="queue: the lane directory ($SP2_LANE_DIR)")
    ap.add_argument("--svc", default="sim")
    ap.add_argument("--assets", action="store_true", help="deploy: the build runs first too")
    a = ap.parse_args(argv)
    if a.verb == "line":
        print(line(shlex.join(cmd), a.machine))
    elif a.verb == "show":
        print(show_table())
    elif a.verb == "backtest":
        print(backtest_report())
    elif a.verb == "backfill":
        print(f"backfill: {hist.backfill()} new records")
    elif a.verb == "pull":
        print(hist.pull())
    elif a.verb == "queue":
        print(queue_line(a.dir or os.environ.get("SP2_LANE_DIR", "/tmp/sp2-lane-gb")))
    else:
        print("\n".join(deploy_lines(a.svc, a.assets)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
