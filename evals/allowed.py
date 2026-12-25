"""Which simulated machines do REAL's recordings allow? The spread a law is judged on, or a policy is trained on, learned from recordings and not guessed.

A simulator is never fitted to one recording here: many machines explain the same run, and a policy that knows only the best of them fails on the next
ball. Each REAL run gives instead the whole set of machines that would have looked like it (neural posterior estimation: a density of the machine's numbers
given the run's `signature`, evals/simgap.py, learned from simulated runs whose machine is known), numbers that go together kept together. The sets of all
runs side by side are the machines `learned` of evals/machines.py draws from. That is a spread to train on, on purpose wider than what one ball and one
machine common to all the runs could be: the lean, the camera and the place on the plate differ between runs.

    uv run --with sbi==0.28.1 python -m evals.allowed pingpong --real real.jsonl --sim wide.jsonl… [--without H] [-o evals/allowed_pingpong.json]

`--sim`: rows of `evals.simgap sim … --wide`. `--without H F2`: these tests of REAL are not learned from, to be what the result is checked against:
`evals.simgap sim … --learned`, then `cover` against them. How sure it may be is measured: the simulated machines are parted in three, no machine in two
parts (a draw is the same machine in every test). From the first it learns; on the second every number's 90 % interval is widened until it holds the true
one 90 times in 100; the third, which had no say in either, says whether it does. Which way the plate leans is not in a run's numbers: how far is, and
`learned` draws the way."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np

from evals import machines

LOGS = ("left", "jitter_mm", "off_mm", "far_mm")  # and the sways: numbers of a run that differ by factors
NETS = 5  # a density each, learned from other halves of chance: together less sure than one
A_RUN = 40  # machines kept of each REAL run
PARTS = (6, 1, 1)  # shares of the simulated machines: learned from, widened on, judged on
FAR = 6.0  # simulated sd: a number of REAL farther out than this says no more than this
ASKED = 0.9  # an interval holds the true number so often
LEAN = ("lean_roll_deg", "lean_pitch_deg")

Rows = list[dict[str, Any]]


def _machine(drawn: dict[str, float]) -> dict[str, float]:
    """The numbers of a drawn machine a run can tell of: its lean's size for its two parts."""
    return {"lean_deg": float(np.hypot(drawn[LEAN[0]], drawn[LEAN[1]]))} | {
        k: v for k, v in drawn.items() if k not in LEAN
    }


def parted(rows: Rows, seed: int = 0) -> list[Rows]:
    """`rows` in PARTS, every run of one drawn machine in the same."""
    draws = sorted({r["draw"] for r in rows})
    part = np.repeat(np.arange(len(PARTS)), PARTS)[np.arange(len(draws)) % sum(PARTS)]
    of = dict(zip(draws, np.random.default_rng(seed).permutation(part).tolist(), strict=True))
    return [[r for r in rows if of[r["draw"]] == i] for i in range(len(PARTS))]


def widening(true: np.ndarray, sets: np.ndarray) -> np.ndarray:
    """How many times wider about its median every number's 90 % interval has to be to hold the true one ASKED of the time; never narrower than it is.
    `true` (runs, numbers), `sets` (runs, machines, numbers). (Split conformal prediction: right for new runs drawn as these, whatever the density.)"""
    tail = 50 * (1 - ASKED)
    low, mid, high = np.percentile(sets, [tail, 50, 100 - tail], axis=1)
    out = np.where(
        true < mid, (mid - true) / np.maximum(mid - low, 1e-12), (true - mid) / np.maximum(high - mid, 1e-12)
    )
    n = len(true)
    return np.maximum(1.0, np.sort(out, axis=0)[min(n, int(np.ceil(ASKED * (n + 1)))) - 1])


def folded(a: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """`a` beyond a bound comes back from it: no heap of machines on the bound itself."""
    w = hi - lo
    return lo + w - np.abs((a - lo) % (2 * w) - w)


class Reader:
    """Learned from the simulated runs `rows`: `machines_of(run)` are machines that would have looked like the run."""

    def __init__(self, rows: Rows, seed: int = 0):
        # (its own tools, which no other part of the repository needs: `--with sbi`)
        torch, sbi, box = (import_module(n) for n in ("torch", "sbi.inference", "sbi.utils"))
        self.torch, self.what = torch, list(_machine(rows[0]["drawn"]))
        self.names, self.tests = list(rows[0]["numbers"]), sorted({r["test"] for r in rows})
        x = np.array([self._numbers(r) for r in rows])
        self.mid, self.sd = x.mean(0), x.std(0) + 1e-9
        ranges = [machines.range_of(k) for k in self.what]
        self.log = np.array([r.log for r in ranges])
        self.lo, self.hi = (self._in(np.array([getattr(r, e) for r in ranges], float)) for e in ("lo", "hi"))
        self.wider = np.ones(len(self.what))
        self.nets = []
        told, drawn = (self._t(np.array(v)) for v in ([self._told(r) for r in rows], self._in(self.true(rows))))
        with tempfile.TemporaryDirectory() as logs, contextlib.chdir(logs):  # (sbi writes its logs where it stands)
            for i in range(NETS):
                torch.manual_seed(seed + i)
                # (the density learned is that of the machines as they were drawn; the prior given here only bounds it)
                net = sbi.NPE(prior=box.BoxUniform(self._t(self.lo), self._t(self.hi)), show_progress_bars=False)
                net.append_simulations(drawn, told).train(training_batch_size=64, stop_after_epochs=20)
                self.nets.append(net.build_posterior())

    def true(self, rows: Rows) -> np.ndarray:
        return np.array([[_machine(r["drawn"])[k] for k in self.what] for r in rows], float)

    def widen(self, rows: Rows) -> None:
        """Make every number's interval as wide as it has to be on `rows`, which it did not learn from."""
        self.wider = widening(self._in(self.true(rows)), np.array([self._set(r, 200) for r in rows]))

    def right(self, rows: Rows) -> np.ndarray:
        """The share of `rows` whose true number is in its 90 % interval, of every number."""
        tail = 50 * (1 - ASKED)
        true, sets = self.true(rows), np.array([self.machines_of(r, 200) for r in rows])
        lo, hi = np.percentile(sets, [tail, 100 - tail], axis=1)
        return ((true >= lo) & (true <= hi)).mean(0)

    def far(self, row: dict[str, Any]) -> dict[str, float]:
        """The run's numbers farther than FAR from the simulated ones' mean, in their sd: the simulator does not know such a run."""
        z = (self._numbers(row) - self.mid) / self.sd
        return {k: round(float(v), 1) for k, v in zip(self.names, z, strict=True) if abs(v) > FAR}

    def machines_of(self, row: dict[str, Any], n: int) -> np.ndarray:
        """`n` machines (n, len(self.what)) in their own units."""
        a = self._set(row, n)
        mid = np.median(a, 0)
        a = folded(mid + self.wider * (a - mid), self.lo, self.hi)
        return np.where(self.log, np.exp(np.where(self.log, a, 0.0)), a)

    def _set(self, row: dict[str, Any], n: int) -> np.ndarray:
        """`n` machines as the densities give them, a scale by its logarithm; the same for the same run."""
        x, each = self._t(self._told(row)), -(-n // NETS)
        self.torch.manual_seed(0)
        a = np.stack([net.sample((each,), x=x, show_progress_bars=False).numpy() for net in self.nets], 1)
        return a.reshape(each * NETS, -1)[:n].astype(float)

    def _numbers(self, row: dict[str, Any]) -> np.ndarray:
        got = row["numbers"]
        return np.array(
            [np.log(max(got[k], 1e-3)) if k in LOGS or k.startswith("sway") else got[k] for k in self.names], float
        )

    def _told(self, row: dict[str, Any]) -> np.ndarray:
        """What a density is asked with: the run's numbers, then which test it was (1 at its place)."""
        if row["test"] not in self.tests:
            raise ValueError(f"no simulated run of {row['test']} was learned from")
        z = np.clip((self._numbers(row) - self.mid) / self.sd, -FAR, FAR)
        return np.concatenate([z, [float(row["test"] == t) for t in self.tests]])

    def _in(self, a: np.ndarray) -> np.ndarray:
        """The machine's numbers as they are drawn: a scale by its logarithm."""
        return np.where(self.log, np.log(np.where(self.log, a, 1.0)), a)

    def _t(self, a: np.ndarray) -> Any:
        return self.torch.tensor(a, dtype=self.torch.float32)


def _said(reader: Reader, judged: Rows, real: np.ndarray, everywhere: np.ndarray) -> list[str]:
    """A line a number: how often its 90 % interval held the truth, and what REAL allows of it. `everywhere`: the drawn machines (n, numbers)."""
    right, n = reader.right(judged), len(judged)
    out = [f"{'':16s} right of 90 %  widened   REAL allows: 5 %     50 %     95 %   of the drawn spread"]
    for j, k in enumerate(reader.what):
        q = np.percentile(real[:, j], [5, 50, 95])
        wide = (q[2] - q[0]) / np.ptp(np.percentile(everywhere[:, j], [5, 95]))
        out.append(
            f"{k:16s} {right[j]:12.0%} {reader.wider[j]:8.2f}   {q[0]:16.3g} {q[1]:8.3g} {q[2]:8.3g} {wide:12.0%}"
        )
    chance = 1.96 * np.sqrt(ASKED * (1 - ASKED) / n)
    return [
        *out,
        f"right in all: {right.mean():.0%}, on {n} runs it was not made with (one number: +-{chance:.0%} by chance)",
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ball")
    ap.add_argument("--real", required=True, type=Path)
    ap.add_argument("--sim", required=True, nargs="+", type=Path)
    ap.add_argument("--without", nargs="*", default=[], help="tests, or modes, of REAL not learned from")
    ap.add_argument("-o", type=Path, default=None)
    a = ap.parse_args(argv)

    def rows(files: list[Path]) -> Rows:
        got = [json.loads(line) for f in files for line in f.read_text().splitlines()]
        return [r for r in got if r["ball"] == a.ball and r["numbers"] is not None]

    sim = rows(a.sim)
    shown, tried, judged = parted(sim)
    real = [r for r in rows([a.real]) if not r["test"].startswith((*a.without, "-"))]
    print(
        f"{a.ball}: runs learned from {len(shown)}, widened on {len(tried)}, judged on {len(judged)}, of REAL {len(real)}"
    )
    reader = Reader(shown)
    reader.widen(tried)
    got = np.concatenate([reader.machines_of(r, A_RUN) for r in real])
    print("\n".join(_said(reader, judged, got, reader.true(sim))))
    for r in real:
        if far := reader.far(r):
            print(f"{r['run']}: no simulated run is like it in {far}")
    if a.o is not None:
        tests = ", ".join(sorted({r["test"] for r in real}))
        head = {
            "ball": a.ball,
            "from": f"{len(real)} REAL runs ({tests}), {len(shown)} simulated ones",
            "names": reader.what,
        }
        lines = ",\n".join(json.dumps([float(f"{v:.4g}") for v in m]) for m in got)
        a.o.write_text(f'{json.dumps(head)[:-1]}, "machines": [\n{lines}\n]}}\n')
    return 0


if __name__ == "__main__":
    sys.exit(main())
