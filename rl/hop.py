"""The ball off the plate (rl/oracle.py's labels): a kick's hop and its bounces, as rl/env.py's MuJoCo ball does them.
Units: mm, s; kicks (T, 3) mm/s on the oracle's grid of dt."""

from __future__ import annotations

import numpy as np


def flights(kick: np.ndarray, k: float, e: float, dt: float, g: float, other: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The ball off the plate and what that does to its kicks (as rl/env.py's MuJoCo ball, measured 2026-10-22:
    tests/test_rl_oracle.py): an upward kick Δv_z flies τ0 = 2·Δv_z/g, then bounces (restitution e) for τ0/(1 − e) in
    all; a first flight shorter than a step is no hop (the env's contact takes ~50 mm/s with 0.04 mm of rise). A
    horizontal kick off the plate keeps its whole Δv; the bounces' contacts turn it to rolling, Δv/(1 + k), spread over
    them; one during another spell off the plate (other: g_eff ≤ 0, or a flight from before the horizon) turns at the
    first step back on it. Returns hop (T,) and the conversion (T, 2) mm/s (a share past the horizon is
    dropped)."""
    T = len(kick)
    hop, corr, trains = np.zeros(T, bool), np.zeros((T, 2)), []
    for t in np.flatnonzero(kick[:, 2] > 0):
        tau0 = 2 * kick[t, 2] / g
        n0 = int(np.floor(tau0 / dt + 1e-9))
        if n0 >= 1:
            n = max(n0, int(np.floor(tau0 / (1 - e) / dt + 1e-9)))
            hop[t: t + n] = True
            trains.append((t, n0, n))
    off = hop | (np.zeros(T, bool) if other is None else other)
    for s in np.flatnonzero(off & (np.abs(kick[:, :2]).sum(1) > 0)):
        share = -kick[s, :2] * k / (1 + k)
        mine = [w for w in trains if w[0] <= s < w[0] + w[2]]
        if mine:  # at its bounces' contacts (each a shorter flight, e·the last), shares falling as e² a contact
            t0 = max(mine, key=lambda w: w[0] + w[2])[0]  # the train it flies in (the longest, if several)
            tau0 = 2 * kick[t0, 2] / g
            hits, w, c, i = [], [], tau0, 0
            while tau0 * e ** i >= dt / 2 and i < 50:  # contacts until the bounces are shorter than half a step
                hits.append(t0 + int(np.floor(c / dt + 1e-9)) + 1)
                w.append(e ** (2 * i))
                i += 1
                c += tau0 * e ** i
            w = np.asarray(w) / np.sum(w)
            for j, f in zip(hits, w):
                if s < j < T:
                    corr[j] += share * f
        elif len(down := np.flatnonzero(~off[s:])):
            corr[s + down[0]] += share
    return hop, corr
