"""The benchmark's primary score: paired regret against the event-causal oracle, in mm.

On each level a policy's realized margin m_pol is its closest approach to the rim over the episode, min_t (R − |x|)
(rl/env.py's episode margin; a fall: how far past the rim the ball was at the fall, at most 0); the regret is
mc − m_pol (rl/bank.py's causal margin: the event-causal oracle's, with the continuous forcing known ahead and no
latency: an upper bound, not a reachable controller's). Binary survival is coarse: two
policies that both keep the ball differ by how much room they left, and a fall by how far it went. Policies are
compared paired: the same levels and the same DR draws (rl/frontier.py run), their per-level difference
bootstrapped, overall and per class (CLASSES: benign, the frontier band, infeasible), as the mean, the IQM (Agarwal et
al. 2021, rliable: the mean of the middle half, robust to a few blown levels) and P(a better) (rliable's probability
of improvement, here per paired level: the fraction with lower regret, ties half). rliable's own bootstrap resamples
runs within tasks; with one run per configuration the variance is the levels', so the resampling is over paired
levels (switch to rliable's stratified bootstrap when configurations get several seeds). RMS distance from the centre is reported (calm tracking), not scored: a crisis move that lets the
ball run out and pulls it back is right and would lose on it.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import trim_mean

BOOT, SEED = 4000, 0
# mc (mm) classes: the LQR survives most of mc ≥ 40 (benign) and few below; mc < 0 no reactive plan survives
CLASSES = {"benign": (40.0, np.inf), "frontier": (0.0, 40.0), "infeasible": (-np.inf, 0.0)}


def realized(survived: np.ndarray, margin: np.ndarray) -> np.ndarray:
    """m_pol (mm): the episode's closest approach; a fall counts at most 0 (a fall through the plate's surface ends
    the episode with the ball inside the rim)."""
    return np.where(survived.astype(bool), margin, np.minimum(margin, 0.0))


def iqm(x: np.ndarray, axis: int = -1) -> np.ndarray:
    """Interquartile mean (rliable's aggregate_iqm)."""
    return trim_mean(x, 0.25, axis=axis)


def better(d: np.ndarray, axis: int = -1) -> np.ndarray:
    """P(a better) from paired differences d = regret(a) − regret(b): the fraction below 0, ties half."""
    return (d < 0).mean(axis) + 0.5 * (d == 0).mean(axis)


def boot(x: np.ndarray, stats: tuple = ("mean",)) -> dict:
    """Each statistic (mean, iqm, better) and its 95 % percentile-bootstrap interval (shared resamples)."""
    x = np.asarray(x, float)
    if not len(x):
        return {"n": 0, **{k: None for k in stats}, **{("ci" if k == "mean" else f"{k}_ci"): [None, None] for k in stats}}
    rs = x[np.random.default_rng(SEED).integers(len(x), size=(BOOT, len(x)))]
    out: dict = {"n": int(len(x))}
    for k in stats:
        f = {"mean": np.mean, "iqm": iqm, "better": better}[k]
        out[k] = float(f(x))
        out["ci" if k == "mean" else f"{k}_ci"] = np.percentile(f(rs, axis=1), [2.5, 97.5]).round(4).tolist()
    return out


def scores(mc: np.ndarray, survived: np.ndarray, margin: np.ndarray, rms: np.ndarray, bins) -> dict:
    """Mean regret over the feasible levels (mc ≥ 0; bootstrap CI), regret per mc bin (the infeasible mc < 0 as its
    own: there mc is how far past the rim the best plan goes, hundreds of mm, against a fall's at most 0, so it would
    swamp the mean), mean RMS (mm), overall and per class."""
    reg = mc - realized(survived, margin)
    edges = [-np.inf, *bins]
    per = [{"bin": [lo, hi], **boot(reg[(mc >= lo) & (mc < hi)])} for lo, hi in zip(edges[:-1], edges[1:])]
    rms = np.asarray(rms, float)
    cls = {k: float(np.mean(rms[w])) if (w := (mc >= lo) & (mc < hi)).any() else None for k, (lo, hi) in CLASSES.items()}
    return {"regret": boot(reg[mc >= 0]), "regret_bins": per, "rms_mm": float(np.mean(rms)) if len(rms) else None,
            "rms_classes": cls}


def paired(mc: np.ndarray, a: dict, b: dict) -> dict:
    """regret(a) − regret(b) per level (negative: a keeps more room): mean, IQM, P(a better), each with its bootstrap
    interval, over the feasible levels (mc ≥ 0, as `scores`) and per class (infeasible its own); a and b are per-level results {survived, margin} on the same levels and draws."""
    ra = mc - realized(np.asarray(a["survived"]), np.asarray(a["margin"]))
    rb = mc - realized(np.asarray(b["survived"]), np.asarray(b["margin"]))
    d, st = ra - rb, ("mean", "iqm", "better")
    return {**boot(d[mc >= 0], st), "classes": {k: boot(d[(mc >= lo) & (mc < hi)], st) for k, (lo, hi) in CLASSES.items()}}


def levels_needed(diff_sd: float, half_width: float = 1.0) -> int:
    """Levels for a paired 95 % interval of ± half_width mm (a 2 mm difference separated) given the per-level
    difference's standard deviation."""
    return int(np.ceil((1.96 * diff_sd / half_width) ** 2))
