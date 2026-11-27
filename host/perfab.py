"""A change's speed against a base, paired: `SP2_LOCAL=1 sh tools/rtf.sh uv run python -m host.perfab <base ref>
[mode …] [--sessions n] [--seconds s] [--window s] [--work <dir>]`. host/perfmodes.py measures CPU s
(process_time), but the CPU s of the same work still move with the machine's load (shared caches, the clock,
the cores it gets): at load 2–3 a mode's µs/tick wanders ±5 µs run to run, more than a 2 µs change. So both
checkouts run at once, each in a process of its own kept for the whole run (imports and JIT warm once), each
with the same session (host/perfmodes.py: built, entered, warmed and started alike; a deterministic run), and
take turns a window at a time: window w of the timed `seconds` (perfmodes' 3 s) in A then B, w + 1 in B then A
(`window` = 2 of perfmodes' chunks: its stream and frame cadence exactly as in one drive), so a drift in load
falls on both alike and each window's difference B − A is one sample of the same work. Out: per mode, each
side's µs/tick over all its windows, their difference, and the median of the windows' differences with its
distribution-free 95 % interval (`sign_ci`: the order statistics a sign test gives), for the total, the kernel
and the Python; and whether each session's end digests agree (behind it, background answers come when they
come: as perfmodes without --inline).

The base: a detached worktree of the ref in /tmp (gone after), its web/assets and cad/out those of the work
(a link: built products, not code), run by the work's interpreter when uv.lock is the same (else `uv run`
there); the ref needs host/perfmodes.py's _enter, _drive, _start, _KernelClock and digest."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from .perfmodes import CHUNK, WARM

TAG = "PERFAB "
SERVE = r"""
import json, sys, time
from balance.plant import ASSETS
from host import perfmodes as M
from host.live import Live
from host.perf import SEED
rig = json.loads((ASSETS / "rig.json").read_text())
out = lambda d: print("PERFAB " + json.dumps(d), flush=True)
out({"ready": True})
for line in sys.stdin:
    cmd, *a = line.split()
    if cmd == "start":
        mode, frames = a[0], []
        live = Live(rig, lambda m: None, powered=True, seed=SEED, background=True)
        kc = M._KernelClock()
        M._enter(live, mode)
        M._drive(live, mode, M.WARM[mode], frames)
        M._start(live, mode)
        out({})
    elif cmd == "window":
        kc.s = kc.n = 0
        t0, s0 = time.process_time(), live.plant.t
        M._drive(live, mode, float(a[0]), frames)
        out({"cpu": time.process_time() - t0, "kernel": kc.s, "calls": kc.n, "ticks": (live.plant.t - s0) * M.RATE})
    else:
        out({"digest": M.digest(live)})
        kc.close()
        live.stop()
"""


def sign_ci(d, level: float = 0.95) -> tuple[float, float]:
    """The distribution-free interval of the median of d: (d_(k), d_(n+1-k)) for the largest k whose two
    tails 2·P(Bin(n, ½) < k) stay ≤ 1 − level; (nan, nan) when none does (n < 6 at 95 %)."""
    x, n = np.sort(np.asarray(d, float)), len(d)
    k, tail = 0, 0.0
    while k < n:
        tail += math.comb(n, k) / 2.0 ** n
        if 2 * tail > 1 - level:
            break
        k += 1
    return (float(x[k - 1]), float(x[n - k])) if k else (math.nan, math.nan)


class Side:
    """A checkout's measuring process."""

    def __init__(self, name: str, root: Path, cmd: list):
        self.name = name
        env = {**os.environ, "PYTHONPATH": str(root)}
        self.proc = subprocess.Popen([*cmd, "-c", SERVE], cwd=root, env=env, text=True, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE)
        self._read()

    def _read(self) -> dict:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            if line.startswith(TAG):
                return json.loads(line[len(TAG):])
        raise RuntimeError(f"{self.name}: its process ended (exit {self.proc.wait()})")

    def ask(self, *cmd) -> dict:
        assert self.proc.stdin is not None
        self.proc.stdin.write(" ".join(map(str, cmd)) + "\n")
        self.proc.stdin.flush()
        return self._read()

    def close(self) -> None:
        if self.proc.stdin is not None:
            self.proc.stdin.close()
        self.proc.wait(timeout=60)


def base_checkout(ref: str, work: Path, tmp: Path) -> tuple[Path, list]:
    root = tmp / "base"
    subprocess.run(["git", "-C", str(work), "worktree", "add", "-q", "--detach", str(root), ref], check=True)
    for d in ("web/assets", "cad/out"):
        if (work / d).exists():
            (root / d).parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(root / d, ignore_errors=True)
            (root / d).symlink_to(work / d)
    same = (root / "uv.lock").read_bytes() == (work / "uv.lock").read_bytes()
    return root, ([sys.executable] if same else ["uv", "run", "--project", str(root), "python"])


def windows(sides: list, mode: str, seconds: float, window: float) -> tuple[list, bool]:
    """One session of each side, its windows taken in turns: ([(A's, B's) each window], the digests agree)."""
    for s in sides:
        s.ask("start", mode)
    got = []
    for w in range(round(seconds / window)):
        pair: list = [None, None]
        for k in (0, 1) if w % 2 == 0 else (1, 0):
            pair[k] = sides[k].ask("window", window)
        got.append(tuple(pair))
    a, b = (s.ask("stop")["digest"] for s in sides)
    return got, a == b


def run(ref: str, modes: list, sessions: int, seconds: float, window: float, work: Path) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="sp2-perfab-"))
    sides: list = []
    try:
        root, cmd = base_checkout(ref, work, tmp)
        sides = [Side("base", root, cmd), Side("work", work, [sys.executable])]
        out = {}
        for mode in modes:
            got, agree = [], True
            for _ in range(sessions):
                g, ok = windows(sides, mode, seconds, window)
                got += g
                agree &= ok
            out[mode] = summary(got, agree)
            print(line(mode, out[mode]), flush=True)
        return out
    finally:
        for s in sides:
            s.close()
        subprocess.run(["git", "-C", str(work), "worktree", "remove", "--force", str(tmp / "base")], check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def summary(got: list, agree: bool) -> dict:
    """µs/tick of each side over all windows, their difference, and the windows' paired differences."""
    def us(side: int, key: str) -> np.ndarray:
        r = [p[side] for p in got]
        x = np.array([q["cpu"] - q["kernel"] if key == "python" else q[key] for q in r])
        return x / np.array([q["ticks"] for q in r]) * 1e6

    res: dict = {"windows": len(got), "digests_agree": agree}
    for key, k in (("total", "cpu"), ("kernel", "kernel"), ("python", "python")):
        xa, xb = us(0, k), us(1, k)
        ticks = np.array([p[0]["ticks"] for p in got])
        ta, tb = (float((x * ticks).sum() / ticks.sum()) for x in (xa, xb))
        res[key] = {"base": ta, "work": tb, "diff": tb - ta, "median": float(np.median(xb - xa)), "ci": sign_ci(xb - xa)}
    return res


def line(mode: str, r: dict) -> str:
    def part(k):
        x = r[k]
        lo, hi = x["ci"]
        return f"{k} {x['diff']:+.1f} (median {x['median']:+.1f} [{lo:+.1f}, {hi:+.1f}])"

    t = r["total"]
    return (f"{mode:8s} base {t['base']:.1f} → work {t['work']:.1f} µs/tick · " + " · ".join(map(part, ("total", "kernel", "python")))
            + f" · rt {1250 / t['base']:.2f} → {1250 / t['work']:.2f} · {r['windows']} windows · digests "
            + ("agree" if r["digests_agree"] else "DIFFER"))


def main(argv: list) -> dict:
    if not argv or argv[0].startswith("-"):
        raise SystemExit(__doc__)
    opt = {k: argv[argv.index(k) + 1] for k in ("--sessions", "--seconds", "--window", "--work") if k in argv}
    modes = [a for a in argv[1:] if a in WARM] or list(WARM)
    return run(argv[0], modes, int(opt.get("--sessions", 2)), float(opt.get("--seconds", 3.0)),
               float(opt.get("--window", 2 * CHUNK)), Path(opt.get("--work", ".")).resolve())


if __name__ == "__main__":
    main(sys.argv[1:])
