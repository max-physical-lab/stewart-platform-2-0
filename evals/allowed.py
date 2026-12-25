"""Which simulated machines do REAL's recordings allow? The spread a law is judged on, or a policy is trained on, learned from recordings and not guessed.

A simulator is never fitted to one recording here: many machines explain the same run, and a policy that knows only the best of them fails on the next
ball. Each REAL run gives instead the whole set of machines that would have looked like it (neural posterior estimation: a density of the machine's numbers
given the run's `signature`, evals/simgap.py, learned from simulated runs whose machine is known). The sets of all runs together, with the numbers that go
together kept together, are the machines `learned` of evals/machines.py draws from.

    uv run --with sbi==0.28.1 python -m evals.allowed pingpong --real real.jsonl --sim wide.jsonl… [--without H] [-o evals/allowed_pingpong.json]

`--sim`: rows of `evals.simgap sim … --wide`. `--without H F2`: these tests of REAL are not learned from, to be what the result is checked against:
`evals.simgap sim … --learned`, then `cover` against them. How sure it may be is measured on simulated runs it was not shown: of its 90 % intervals 90 %
have to hold the true number. Where fewer do, every set is spread about its middle until they do. Which way the plate leans is not in a run's numbers: how
far is, and `learned` draws the way."""

from __future__ import annotations

import argparse
import json
import sys
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np

from evals import machines

LOGS = ("left", "jitter_mm", "off_mm", "far_mm")  # and the sways: numbers of a run that differ by factors
NETS = 5  # a density each, learned from other halves of chance: together less sure than one
A_RUN = 40  # machines kept of each REAL run
HELD = 8  # one simulated run in so many is not learned from
FAR = 6.0  # simulated sd: a number of REAL farther out than this says no more than this


def _machine(drawn: dict[str, float]) -> dict[str, float]:
    """The numbers of a drawn machine a run can tell of: its lean's size for its two parts."""
    lean = {"lean_deg": float(np.hypot(drawn["lean_roll_deg"], drawn["lean_pitch_deg"]))}
    return lean | {k: v for k, v in drawn.items() if k not in ("lean_roll_deg", "lean_pitch_deg")}


def _table(rows: list[dict[str, Any]], names: list[str], tests: list[str]) -> np.ndarray:
    """A row a run: its numbers, then which test it was (1 at its column)."""

    def number(k: str, v: float) -> float:
        return float(np.log(max(v, 1e-3))) if k in LOGS or k.startswith("sway") else v

    return np.array(
        [[number(k, r["numbers"][k]) for k in names] + [float(r["test"] == t) for t in tests] for r in rows]
    )


class Reader:
    """Learned from simulated `rows`: `machines_of(run)` are machines that would have looked like the run."""

    def __init__(self, rows: list[dict[str, Any]], seed: int = 0):
        # (its own tools, which no other part of the repository needs: `--with sbi`)
        torch, sbi, box = (import_module(n) for n in ("torch", "sbi.inference", "sbi.utils"))
        self.torch, self.what = torch, list(_machine(rows[0]["drawn"]))
        self.names, self.tests = list(rows[0]["numbers"]), sorted({r["test"] for r in rows})
        x = _table(rows, self.names, self.tests)
        n = len(self.names)
        self.mid, self.sd = x[:, :n].mean(0), x[:, :n].std(0) + 1e-9
        ranges = [machines.range_of(k) for k in self.what]
        self.log = np.array([r.log for r in ranges])
        lo, hi = (self._in(np.array([getattr(r, e) for r in ranges], float)) for e in ("lo", "hi"))
        self.lo, self.hi, self.spread = lo, hi, 1.0
        drawn = self._in(self.true(rows))
        self.nets = []
        for i in range(NETS):
            torch.manual_seed(seed + i)
            net = sbi.NPE(prior=box.BoxUniform(self._t(lo), self._t(hi)), show_progress_bars=False)
            net.append_simulations(self._t(drawn), self._t(self._x(x))).train(
                training_batch_size=64, stop_after_epochs=20
            )
            self.nets.append(net.build_posterior())

    def true(self, rows: list[dict[str, Any]]) -> np.ndarray:
        return np.array([[_machine(r["drawn"])[k] for k in self.what] for r in rows], float)

    def right(self, rows: list[dict[str, Any]]) -> np.ndarray:
        """The share of simulated `rows` whose true number is in its 90 % interval, a number of `what` each."""
        true, sets = self.true(rows), np.array([self.machines_of(r, 200) for r in rows])
        lo, hi = np.percentile(sets, [5, 95], axis=1)
        return ((true >= lo) & (true <= hi)).mean(0)

    def own_up(self, rows: list[dict[str, Any]]) -> None:
        """Spread every set about its middle until the intervals are right as often as they say, on `rows` it was not shown."""
        while self.right(rows).mean() < 0.9 and self.spread < 3.0:
            self.spread += 0.1

    def _t(self, a: np.ndarray) -> Any:
        return self.torch.tensor(a, dtype=self.torch.float32)

    def _x(self, x: np.ndarray) -> np.ndarray:
        n = len(self.names)
        return np.column_stack([np.clip((x[:, :n] - self.mid) / self.sd, -FAR, FAR), x[:, n:]])

    def _in(self, a: np.ndarray) -> np.ndarray:
        """The machine's numbers as they are drawn: a scale by its logarithm."""
        return np.where(self.log, np.log(np.where(self.log, a, 1.0)), a)

    def machines_of(self, row: dict[str, Any], n: int) -> np.ndarray:
        """`n` machines (n, len(self.what)) in their own units."""
        x = self._t(self._x(_table([row], self.names, self.tests))[0])
        got = [net.sample((-(-n // NETS),), x=x, show_progress_bars=False).numpy() for net in self.nets]
        a = np.concatenate(got)[np.random.default_rng(0).permutation(NETS * -(-n // NETS))[:n]].astype(float)
        a = np.clip(np.median(a, 0) + self.spread * (a - np.median(a, 0)), self.lo, self.hi)
        return np.where(self.log, np.exp(np.where(self.log, a, 0.0)), a)


def _said(reader: Reader, held: list[dict[str, Any]], real: np.ndarray, everywhere: np.ndarray) -> list[str]:
    """A line a number: how often its 90 % interval held the truth, and what REAL allows of it. `everywhere`: the drawn machines (n, numbers)."""
    right = reader.right(held)
    out = [f"{'':16s} right of 90 %    REAL allows: 5 %     50 %     95 %   of the drawn spread"]
    for j, k in enumerate(reader.what):
        q = np.percentile(real[:, j], [5, 50, 95])
        wide = (q[2] - q[0]) / np.ptp(np.percentile(everywhere[:, j], [5, 95]))
        out.append(f"{k:16s} {right[j]:12.0%}   {q[0]:16.3g} {q[1]:8.3g} {q[2]:8.3g} {wide:12.0%}")
    return [*out, f"right in all: {right.mean():.0%}, every set spread x {reader.spread:.1f}"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ball")
    ap.add_argument("--real", required=True, type=Path)
    ap.add_argument("--sim", required=True, nargs="+", type=Path)
    ap.add_argument("--without", nargs="*", default=[], help="tests, or modes, of REAL not learned from")
    ap.add_argument("-o", type=Path, default=None)
    a = ap.parse_args(argv)

    def rows(files: list[Path]) -> list[dict[str, Any]]:
        got = [json.loads(line) for f in files for line in f.read_text().splitlines()]
        return [r for r in got if r["ball"] == a.ball and r["numbers"] is not None]

    sim = rows(a.sim)
    tests = {r["test"] for r in sim}
    real = [r for r in rows([a.real]) if r["test"] in tests and not r["test"].startswith(tuple(a.without) or ("-",))]
    order = np.random.default_rng(0).permutation(len(sim))
    held, shown = ([sim[i] for i in part] for part in (order[: len(sim) // HELD], order[len(sim) // HELD :]))
    print(f"{a.ball}: {len(shown)} simulated runs learned from, {len(held)} held back, {len(real)} of REAL", flush=True)
    reader = Reader(shown)
    reader.own_up(held)
    got = np.concatenate([reader.machines_of(r, A_RUN) for r in real])
    print("\n".join(_said(reader, held, got, reader.true(sim))))
    if a.o is not None:
        doc = {
            "ball": a.ball,
            "from": f"{len(real)} REAL runs ({', '.join(sorted({r['test'] for r in real}))}), {len(shown)} simulated ones",
            "names": reader.what,
            "machines": [[float(f"{v:.4g}") for v in m] for m in got],
        }
        head = json.dumps({k: doc[k] for k in ("ball", "from", "names")}, ensure_ascii=False)
        lines = ",\n".join(json.dumps(m) for m in doc["machines"])
        a.o.write_text(f'{head[:-1]}, "machines": [\n{lines}\n]}}\n')
    return 0


if __name__ == "__main__":
    sys.exit(main())
