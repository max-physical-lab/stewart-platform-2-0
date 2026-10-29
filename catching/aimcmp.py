"""The aim-law arms against the main line, row by row, paired (docs/catching-frontier.md §4, "aim law").

    uv run python -m catching.aimcmp design/out/catching/aim design/out/felix [--base default] [--rows vh1000p180 …]

Every frontier file under the paths: the name is `<variant>-<row>-lv<level>[-<spec>…][-ceil<name>]`; the arm is what follows the level, the base the same row
with nothing after it. Trials are matched by catching/compare.py key (ball, h, r, φ, i, seed, throw), so a row's two seeds pool and every arm is paired
on the trials it shares with the base. Prints a markdown table: caught/n, the paired gain with its bootstrap CI (+won −lost), `violated`, the machine
contacts and joint limits the ceiling Watch counted, the plate tilt p99/max, and why the lost were lost.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from .compare import cause, load, paired

HEAD = ("| arm | n | caught (base → arm) | Δ pts [95 % CI] (+won −lost) | violated | machine contact trials | joint-limit trials | plate tilt p99 / max "
        "| lost: why |\n|---|---|---|---|---|---|---|---|---|")


def split(name: str, base: str) -> tuple[str, str]:
    """(row, arm) of a variant name: `default-vh1000p180-lv0.0577-aim_exact1` -> (`vh1000p180`, `aim_exact1`); the drop row has none (`drop`)."""
    m = re.fullmatch(rf"{re.escape(base)}(?:-(vh[\d.]+p[\d.]+))?-lv[\d.]+(?:-(.*))?", name)
    if not m:
        return name, ""
    return m.group(1) or "drop", m.group(2) or ""


def line(arm: str, ts: list[dict], base: list[dict], rng) -> str:
    g: dict[str, Any] = paired(base, ts, rng) if arm else {"n": 0}
    tm = [t["tilt_max"] for t in ts if t.get("tilt_max") is not None]
    won = sum(not t["lost"] for t in ts)
    gain = f"{100 * g['gain']:+.1f} [{100 * g['ci'][0]:+.1f}, {100 * g['ci'][1]:+.1f}] (+{g['won']} −{g['lost']})" if g.get("n") else ""
    from .compare import key

    kk = {key(t) for t in ts}
    prior = sum(not t["lost"] for t in base if key(t) in kk) if arm else None  # (the base on the trials the arm ran)
    lost = ", ".join(f"{k} {v}" for k, v in Counter(cause(t) for t in ts if t["lost"]).most_common())
    return (f"| {arm or 'main'} | {len(ts)} | {(str(prior) + ' → ') if prior is not None else ''}{won} | {gain} | {sum(bool(t.get('violated')) for t in ts)} "
            f"| {sum(t.get('ceil_con', 0) > 0 for t in ts)} | {sum(t.get('ceil_lim', 0) > 0 for t in ts)} "
            f"| {np.percentile(tm, 99) if tm else 0:.1f} / {max(tm, default=0):.1f} | {lost} |")


def why(arm: str, ts: list[dict]) -> str:
    """One arm's steer counters (per trial, mean over the trials that have them): the shield's cut of the tilt the plan asked [ticks asked > 0.5°,
    ticks cut > 0.05°, deg cut], the fits taken, and which check refused which try (catching/steerexact.py `_refuse`)."""
    ts = [t for t in ts if t.get("shield_cut") and "steer_refuse" in t.get("counts", {})]
    if not ts:
        return f"| {arm or 'main'} | 0 |"
    m = lambda xs: float(np.mean(xs))
    cut = [m([t["shield_cut"][i] for t in ts]) for i in range(3)]
    tot: dict[str, Counter] = {k: Counter() for k in ("steer_fit", "steer_refuse")}
    for t in ts:
        for k, c in tot.items():
            c.update(t["counts"][k])
    fmt = lambda c: " ".join(f"{k} {v / len(ts):.1f}" for k, v in sorted(c.items()) if v / len(ts) >= 0.05)
    return f"| {arm or 'main'} | {len(ts)} | {cut[0]:.0f} / {cut[1]:.0f} / {cut[2]:.1f} | {fmt(tot['steer_fit'])} | {fmt(tot['steer_refuse'])} |"


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("paths", type=Path, nargs="+")
    ap.add_argument("--base", default="default")
    ap.add_argument("--rows", nargs="*", default=None)
    ap.add_argument("--ball", default=None, help="only this ball (golf | pingpong)")
    ap.add_argument("--why", action="store_true", help="also the steer counters per arm: the shield's cut, the fits, the refusals")
    ap.add_argument("--pool", action="store_true", help="also an ALL row per arm (the arms' trials pooled over rows)")
    a = ap.parse_args()
    runs = load(a.paths)
    if a.ball:
        runs = {k: [t for t in ts if t["ball"] == a.ball] for k, ts in runs.items()}
    rng = np.random.default_rng(0)
    rows: dict[str, dict[str, list[dict]]] = {}
    for name, ts in runs.items():
        row, arm = split(name, a.base)
        if row != name and (a.rows is None or row in a.rows):
            rows.setdefault(row, {})[arm] = ts
    pooled: dict[str, tuple[list, list]] = {}
    for row in sorted(rows):
        arms = rows[row]
        if "" not in arms:
            continue
        print(f"\n### {row}\n\n{HEAD}")
        whys = []
        for arm in ["", *sorted(x for x in arms if x)]:
            ts = arms[arm]
            keep = {(t["ball"], t["h"], t["r"], t["phi"], t["i"], t["seed"]) for t in arms[""]}
            ts = ts if not arm else [t for t in ts if (t["ball"], t["h"], t["r"], t["phi"], t["i"], t["seed"]) in keep]
            print(line(arm, ts, arms[""], rng))
            whys.append(why(arm, ts))
            if arm:
                p = pooled.setdefault(arm, ([], []))
                p[0].extend(arms[""]); p[1].extend(ts)
        if a.why:
            print("\n| arm | n | shield cut: ticks asked / cut / deg | fits (per trial) | refused try:check (per trial) |\n|---|---|---|---|---|\n" + "\n".join(whys))
    if a.pool and pooled:
        print(f"\n### ALL (rows pooled; the base of each arm = the same rows)\n\n{HEAD}")
        for arm in sorted(pooled):
            print(line(arm, pooled[arm][1], pooled[arm][0], rng))


if __name__ == "__main__":
    main()
