"""The tap and push ladders along the σ line (host/tapsweep.py ladder on design/studies/taps-line.json):
per held pose, σ_min(Ã) at the setpoint it reached (mech/singmap.py at), and per direction the linear
gain (peak per unit J at the smallest J), the plate's and the crank's, and the margin (the largest J that
survived) with its failure; against home's ladders (the standard sweep).

    uv run python -m host.tapline --line DIR --home DIR [-o DIR]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .tapreport import INK, MUTED, SERIES, _style, plt

DIRS = ("+x", "+y", "-z", "yaw", "worst", "push +x", "push -z")
ANGULAR = ("yaw", "roll", "pitch")


def cell(lad: dict) -> dict:
    r0 = lad["runs"][0]
    peak = r0["peakDeg"] if lad["dir"] in ANGULAR else r0["peakMm"]
    why = (lad.get("why") or "").split(":")[0]
    return {"gain": peak / r0["J"], "crank": r0["peakCrank"] / r0["J"], "margin": lad["margin"],
            "why": "trip" if why.startswith("trip") else "space" if "motion space" in why else why or "-"}


def rows(line: Path, home: Path) -> tuple[list, dict]:
    """[{pose, sA, dirs: {dir: cell}}] high σ first, one per reached setpoint (the wall stopped several
    of a line at one: once), and home's cells."""
    from mech.singmap import at  # noqa: PLC0415 — the kinematics only
    data = json.loads((line / "ladders.json").read_text())
    m = at({k: v["at"] for k, v in data["reached"].items()})
    out, seen = [], set()
    for k, v in data["reached"].items():
        key = tuple(np.round(v["at"], 1))
        if k not in m or key in seen:
            continue
        seen.add(key)
        out.append({"pose": k, "sA": m[k]["sA"], "dirs": {l["dir"]: cell(l) for l in data["ladders"] if l["pose"] == k}})
    ref = {l["dir"]: cell(l) for l in json.loads((home / "ladders.json").read_text())["ladders"] if l["pose"] == "home"}
    return sorted(out, key=lambda r: -r["sA"]), ref


def table(rs: list, ref: dict) -> str:
    head = "| σ_min(Ã) | " + " | ".join(DIRS) + " |\n|---|" + "---|" * len(DIRS) + "\n"
    fmt = lambda c: f"{c['gain']:.3g}／{c['margin']:.3g} {c['why']}" if c else "—"  # noqa: E731
    body = ["| home | " + " | ".join(fmt(ref.get(d)) for d in DIRS) + " |"]
    body += [f"| {r['sA']:.3f} | " + " | ".join(fmt(r["dirs"].get(d)) for d in DIRS) + " |" for r in rs]
    return head + "\n".join(body) + "\n"


def figure(rs: list, out: Path) -> None:
    """Gain and margin per direction against the line's first pose (home has no push or worst ladders)."""
    fig, axs = plt.subplots(1, 2, figsize=(11, 4), constrained_layout=True)
    s, ref = [r["sA"] for r in rs], rs[0]["dirs"]
    for n, d in enumerate(DIRS):
        g = [r["dirs"][d]["gain"] / ref[d]["gain"] if d in r["dirs"] else np.nan for r in rs]
        mg = [r["dirs"][d]["margin"] / ref[d]["margin"] if d in r["dirs"] else np.nan for r in rs]
        axs[0].plot(s, g, color=SERIES[n], marker="o", lw=1.4, label=d)
        axs[1].plot(s, mg, color=SERIES[n], marker="o", lw=1.4, label=d)
    axs[0].set_ylabel(f"linear gain / at σ {s[0]:.2f}", fontsize=9)
    axs[1].set_ylabel(f"margin (largest J survived) / at σ {s[0]:.2f}", fontsize=9)
    for ax in axs:
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.invert_xaxis()
        ax.set_xticks([0.8, 0.5, 0.25, 0.1], ["0.8", "0.5", "0.25", "0.1"], minor=False)
        ax.set_xticks([], minor=True)
        ax.axhline(1, color=MUTED, lw=0.8, ls=":")
        ax.set_xlabel("σ_min of the rod lines Ã at the held setpoint (home 0.93)", fontsize=9)
        ax.legend(fontsize=8, frameon=False)
        _style(ax)
    fig.suptitle("Home → near-singular pose A: taps move the plate more and it survives less", fontsize=10, color=INK)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--line", type=Path, required=True, help="tapsweep ladder dir on the σ line")
    ap.add_argument("--home", type=Path, required=True, help="tapsweep ladder dir with home's ladders")
    ap.add_argument("--only", default="", help="keep poses whose name holds this (e.g. 'near-sing A')")
    ap.add_argument("-o", "--out", type=Path, default=Path("docs/impulse"))
    a = ap.parse_args()
    rs, ref = rows(a.line, a.home)
    rs = [r for r in rs if a.only in r["pose"]]
    a.out.mkdir(parents=True, exist_ok=True)
    figure(rs, a.out / "singular_line_taps.png")
    print(table(rs, ref))


if __name__ == "__main__":
    main()
