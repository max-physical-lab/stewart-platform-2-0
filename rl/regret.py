"""The benchmark's primary score: paired regret against the event-causal oracle, in mm.

On each level a policy's realized margin m_pol is its closest approach to the rim over the episode, min_t (R − |x|)
(rl/env.py's episode margin; a fall: how far past the rim the ball was at the fall, at most 0); the regret is
mc − m_pol (rl/bank.py's causal margin: what the best reactive plan keeps). Binary survival is coarse: two
policies that both keep the ball differ by how much room they left, and a fall by how far it went. Policies are
compared paired: the same levels and the same DR draws (rl/frontier.py run), their per-level difference
bootstrapped. RMS distance from the centre is reported (calm tracking), not scored: a crisis move that lets the
ball run out and pulls it back is right and would lose on it.
"""

from __future__ import annotations

import numpy as np

BOOT, SEED = 4000, 0


def realized(survived: np.ndarray, margin: np.ndarray) -> np.ndarray:
    """m_pol (mm): the episode's closest approach; a fall counts at most 0 (a fall through the plate's surface ends
    the episode with the ball inside the rim)."""
    return np.where(survived.astype(bool), margin, np.minimum(margin, 0.0))


def boot(x: np.ndarray) -> dict:
    """Mean and its 95 % percentile-bootstrap interval."""
    x = np.asarray(x, float)
    if not len(x):
        return {"n": 0, "mean": None, "ci": [None, None]}
    rng = np.random.default_rng(SEED)
    means = x[rng.integers(len(x), size=(BOOT, len(x)))].mean(1)
    return {"n": int(len(x)), "mean": float(x.mean()), "ci": np.percentile(means, [2.5, 97.5]).round(4).tolist()}


def scores(mc: np.ndarray, survived: np.ndarray, margin: np.ndarray, rms: np.ndarray, bins) -> dict:
    """Mean regret (bootstrap CI), regret per mc bin (the infeasible mc < 0 as its own), mean RMS (mm)."""
    reg = mc - realized(survived, margin)
    edges = [-np.inf, *bins]
    per = [{"bin": [lo, hi], **boot(reg[(mc >= lo) & (mc < hi)])} for lo, hi in zip(edges[:-1], edges[1:])]
    return {"regret": boot(reg), "regret_bins": per, "rms_mm": float(np.mean(rms)) if len(rms) else None}


def paired(mc: np.ndarray, a: dict, b: dict) -> dict:
    """regret(a) − regret(b) per level (negative: a keeps more room), its mean and bootstrap interval; a and b are
    per-level results {survived, margin} on the same levels and draws."""
    ra = mc - realized(np.asarray(a["survived"]), np.asarray(a["margin"]))
    rb = mc - realized(np.asarray(b["survived"]), np.asarray(b["margin"]))
    return boot(ra - rb)


def levels_needed(diff_sd: float, half_width: float = 1.0) -> int:
    """Levels for a paired 95 % interval of ± half_width mm (a 2 mm difference separated) given the per-level
    difference's standard deviation."""
    return int(np.ceil((1.96 * diff_sd / half_width) ** 2))
