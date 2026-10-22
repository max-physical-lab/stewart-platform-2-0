"""The curriculum's teacher: which level each new episode plays, and how wide the domain randomization is.

Mixture per sampled episode (docs/rl.md, Curriculum):
- ANCHOR (25 %): a fresh nominal level (rl/disturb.py at d ∈ ANCHOR_D: phase 1's Monte Carlo kinds and sizes);
- FRONTIER (45 %): a bank level whose causal margin mc lies in [m* − δ, m* + δ], stratified across families (a
  family bitmask drawn uniformly among those the band holds, then a level of it). Every WINDOW frontier
  episodes: success ≥ PROMOTE → m* −= STEP (harder), < DEMOTE → m* += STEP;
- REPLAY (25 %): prioritized level replay (Jiang et al. 2021) over the bank levels played so far, by regret
  (mc − the agent's margin)/R ≥ 0 (the oracle's closest approach against the agent's: a fall counts its full
  shortfall), rank-based P ∝ rank^(−1/β), mixed with staleness ρ;
- INFEASIBLE (5 %): bank levels with mc < 0 (scored on damage only by the benchmark; here they teach recovery);
- UNIFORM (0 %): a bank level uniformly (`mix` sets the shares: an ablation, e.g. a benign-only pool).
A source with no level to give leaves the episode its anchor.
ADR (Akkaya et al. 2019) per axis of the per-env draws (rl/dr.py: latency, noise, level, delay, the drive's four
scales): a width λ ∈ [λ_min, 1] of the physically plausible range (DRSpec's: bringup §7's 2σ); a fraction
P_BOUNDARY of episodes puts one axis at its current boundary; boundary success over ADR_WINDOW episodes ≥ ADR_HI
widens it by ADR_STEP, ≤ ADR_LO narrows it.
`ids` encode the source: bank index·4 + source (0 frontier, 1 replay, 2 infeasible, 3 uniform), −1 anchor. The whole state
is a dict of arrays (`state`, `load`): a checkpoint resumes it exactly.
"""

from __future__ import annotations

import numpy as np

from .disturb import FAMILIES, Levels, draw
from .dr import ADR_AXES

MIX = {"anchor": 0.25, "frontier": 0.45, "replay": 0.25, "infeasible": 0.05, "uniform": 0.0}
ANCHOR_D = (0.2, 1.0)
M0, STEP, DELTA, WINDOW, PROMOTE, DEMOTE = 80.0, 5.0, 10.0, 256, 0.8, 0.5
BETA, RHO = 0.3, 0.3
AXES = ADR_AXES
LAM_MIN, P_BOUNDARY, ADR_WINDOW, ADR_HI, ADR_LO, ADR_STEP = 0.25, 0.2, 64, 0.8, 0.5, 0.05


class Teacher:
    def __init__(self, bank: Levels, margins: np.ndarray, R: float, seed: int = 0, duration: float = 10.0, hold_out=(),
                 mix: dict | None = None, key: str = ""):
        """hold_out: families no episode may contain (the frontier's held-out family): bank levels with them are
        dropped here, and the anchors are drawn without them. mix: the sources' shares over MIX's (normalized). key:
        the bank's identity (its labels' hash, the pool): a saved state is per bank index, so load refuses another's."""
        self.mix = np.array(list({**MIX, **(mix or {})}.values()), float)
        self.mix /= self.mix.sum()
        held = sum(1 << FAMILIES.index(f) for f in hold_out)
        keep = np.flatnonzero((bank.family & held) == 0)
        self.bank, self.mc, self.R, self.duration = bank.take(keep), margins[keep, 1], R, duration
        self.hold_out = tuple(hold_out)
        self.key = {"n": len(keep), "bank": key, "hold_out": list(self.hold_out), "mix": self.mix.round(12).tolist()}
        self.rng = np.random.default_rng(seed)
        n = len(self.bank)
        self.m_star, self.win = M0, []  # frontier successes since the last move
        self.score, self.seen_at, self.played = np.zeros(n), np.zeros(n, np.int64), np.zeros(n, bool)
        self.clock = 0
        self.lam = np.full(len(AXES), LAM_MIN)
        self.adr_hits = {a: [] for a in AXES}
        self.boundary: dict[int, int] = {}  # pending boundary episodes: env slot key -> axis (set by the env)
        self.fam_stats = np.zeros((1 << len(FAMILIES), 2))  # per family bitmask: episodes, survived
        self.history: list[dict] = []

    # -- sampling --------------------------------------------------------------------------------
    def sample(self, k: int, rng: np.random.Generator | None = None) -> tuple[Levels, np.ndarray]:
        del rng  # the teacher's own generator: its state is checkpointed with it
        src = self.rng.choice(len(MIX), size=k, p=self.mix)
        ids = np.full(k, -1)
        out = draw(self.rng, k, self.rng.uniform(*ANCHOR_D, k), self.duration, hold_out=self.hold_out)
        for s, name in ((1, "frontier"), (2, "replay"), (3, "infeasible"), (4, "uniform")):
            j = np.flatnonzero(src == s)
            if not len(j):
                continue
            idx = getattr(self, "_" + name)(len(j))
            if idx is None:
                continue
            out.put(j, self.bank.take(idx))
            ids[j] = idx * 4 + (s - 1)
        return out, ids

    def _frontier(self, k: int):
        band = np.flatnonzero(np.abs(self.mc - self.m_star) <= DELTA)
        if not len(band):
            return None
        fams = self.bank.family[band]
        kinds = np.unique(fams)
        pick = self.rng.choice(kinds, k)
        return np.array([self.rng.choice(band[fams == f]) for f in pick])

    def _replay(self, k: int):
        seen = np.flatnonzero(self.played)
        if len(seen) < 16:
            return self._frontier(k)
        rank = np.empty(len(seen))
        rank[np.argsort(-self.score[seen])] = np.arange(1, len(seen) + 1)
        p_score = rank ** (-1 / BETA)
        p_stale = (self.clock - self.seen_at[seen]).astype(float) + 1e-9
        p = (1 - RHO) * p_score / p_score.sum() + RHO * p_stale / p_stale.sum()
        return self.rng.choice(seen, k, p=p / p.sum())

    def _infeasible(self, k: int):
        bad = np.flatnonzero(self.mc < 0)
        return self.rng.choice(bad, k) if len(bad) else None

    def _uniform(self, k: int):
        return self.rng.choice(len(self.bank), k) if len(self.bank) else None

    # -- feedback --------------------------------------------------------------------------------
    def report(self, ids, survived, margin, ret) -> None:
        del ret  # the teacher reads margins, not the reward's units
        self.clock += 1
        for i, ok, m in zip(np.asarray(ids).tolist(), np.asarray(survived).tolist(), np.asarray(margin).tolist()):
            if i < 0:
                continue
            b, s = divmod(i, 4)
            self.played[b], self.seen_at[b] = True, self.clock
            self.score[b] = max(0.0, (self.mc[b] - m) / self.R)
            f = int(self.bank.family[b])
            self.fam_stats[f] += (1, bool(ok))
            if s == 0:
                self.win.append(bool(ok))
        if len(self.win) >= WINDOW:
            rate = float(np.mean(self.win))
            moved = -STEP if rate >= PROMOTE else (STEP if rate < DEMOTE else 0.0)
            self.m_star = float(np.clip(self.m_star + moved, 0.0, self.R))  # the band stays where levels are
            self.history.append({"clock": self.clock, "m_star": self.m_star, "frontier_success": rate})
            self.win = []

    def adr_report(self, axis: int, success: bool) -> None:
        h = self.adr_hits[AXES[axis]]
        h.append(success)
        if len(h) >= ADR_WINDOW:
            r = float(np.mean(h))
            if r >= ADR_HI:
                self.lam[axis] = min(1.0, self.lam[axis] + ADR_STEP)
            elif r <= ADR_LO:
                self.lam[axis] = max(LAM_MIN, self.lam[axis] - ADR_STEP)
            h.clear()

    # -- checkpoint ------------------------------------------------------------------------------
    def state(self) -> dict:
        return {"m_star": self.m_star, "win": list(self.win), "score": self.score.copy(), "seen_at": self.seen_at.copy(),
                "played": self.played.copy(), "clock": self.clock, "lam": self.lam.copy(),
                "adr_hits": {k: list(v) for k, v in self.adr_hits.items()}, "fam_stats": self.fam_stats.copy(),
                "history": list(self.history), "rng": self.rng.bit_generator.state, "key": self.key}

    def load(self, st: dict) -> None:
        if st.get("key") != self.key:
            raise RuntimeError(f"the teacher's saved state is of another bank or pool ({st.get('key')}, now {self.key}): "
                               "a fresh run, not a resume")
        self.m_star, self.win, self.clock = st["m_star"], list(st["win"]), st["clock"]
        self.score, self.seen_at, self.played = st["score"].copy(), st["seen_at"].copy(), st["played"].copy()
        self.lam, self.fam_stats, self.history = st["lam"].copy(), st["fam_stats"].copy(), list(st["history"])
        self.adr_hits = {k: list(v) for k, v in st["adr_hits"].items()}
        self.rng.bit_generator.state = st["rng"]


class Fixed:
    """The plainest teacher: fresh levels at one difficulty."""

    def __init__(self, d: float = 0.5, duration: float = 10.0):
        self.d, self.duration = d, duration

    def sample(self, k: int, rng: np.random.Generator) -> tuple[Levels, np.ndarray]:
        return draw(rng, k, self.d, self.duration), np.full(k, -1)

    def report(self, ids, survived, margin, ret) -> None:
        del ids, survived, margin, ret  # nothing to learn from
