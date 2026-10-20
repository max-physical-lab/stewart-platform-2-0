"""The stability battery's report as Markdown (host/battery.py): a table per
kind of disturbance (the margin in each mode, why the next rung failed, the
response at the margin) and the frequency response of each chirp."""

from __future__ import annotations

import numpy as np

FREQS = (0.8, 1, 2, 5, 10, 20, 40, 50, 60)  # inside the bands (host/frf.py: 0.5–100 Hz less the fades; the drive modes are 41, 50, 55)


def _g(x, n=3) -> str:
    return "—" if x is None else f"{x:.{n}g}"


def markdown(rep: dict) -> str:
    lines = [f"# Stability battery (seed {rep['seed']}, {rep['wall_s'] / 60:.1f} min)", "",
             "Margin: the largest disturbance survived (no trip, ball kept, inside the motion space, settled); "
             "the response columns are at the margin. Deviation: pose less an undisturbed run of the same seed.", ""]
    by: dict = {}
    for r in rep["ladders"]:
        by.setdefault(r["name"], []).append(r)
    for name, rs in by.items():
        unit = rs[0]["unit"]
        lines += [f"## {name}", "", f"| mode | margin ({unit}) | fails at | why | peak mm | peak ° | settle s | torque share | sag mm |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in rs:
            at = next((x for x in r["runs"] if x[r["field"]] == r["margin"]), {})
            sag = at.get("sag")
            why = r["why"] or next((f"next refused: {x['refused']}" for x in r["runs"] if "refused" in x), "survived to the top")
            lines.append(f"| {r['mode']} | {_g(r['margin'])} | {_g(r['fails'])} | {why} | "
                         f"{_g(at.get('peakMm'))} | {_g(at.get('peakDeg'))} | {_g(at.get('settle'))} | "
                         f"{_g(at.get('load'), 2)} | {_g(None if sag is None else float(np.linalg.norm(sag[:3])))} |")
        lines.append("")
    if rep["frf"]:
        lines += ["## Frequency response (Stream-hold at home, chirp 0.5–100 Hz)", "",
                  "| input → output | static | resonance Hz | peak / static | " + " | ".join(f"{f} Hz" for f in FREQS) + " |",
                  "|---|---|---|---|" + "---|" * len(FREQS)]
        for r in rep["frf"]:
            f, g, ph = np.array(r["f"]), np.array(r["gain"]), np.array(r["phase"])
            cells = [f"{np.interp(x, f, g) / g[0]:.2g} ∠{np.interp(x, f, ph):.0f}°" if f[0] <= x <= f[-1] else "—"
                     for x in FREQS]
            pk = r["peak"]
            lines.append(f"| {r['name']} | {pk['static']:.3g} {r['units']} | {pk['f']:.1f} | {pk['gain'] / pk['static']:.2f} | "
                         + " | ".join(cells) + " |")
        lines += ["", "Static: the gain in the lowest band (≈ 0.7 Hz). Cells: gain relative to it ∠ phase. "
                  "Coherence per band in report.json.", ""]
    return "\n".join(lines)
