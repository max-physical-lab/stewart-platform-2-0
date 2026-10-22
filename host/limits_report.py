"""host/limits.py's report as Markdown: per ladder and direction the limit (worst and median over the seeds),
then the steady error, the settling of a 60 mm offset and the sensitivity S(f) of the table shake."""

from __future__ import annotations

import numpy as np


def fmt_g(x, n=3) -> str:
    return "—" if x is None else f"{x:.{n}g}"


def summary(rep: dict) -> dict:
    """{ladder: {direction: (worst, median, unit)}}: a None margin (failed at the first rung) counts as 0."""
    by: dict = {}
    for r in rep["ladders"]:
        by.setdefault(r["name"], {}).setdefault(r["dir"], []).append(r["margin"] or 0.0)
    unit = {r["name"]: r["unit"] for r in rep["ladders"]}
    return {n: {d: (min(v), float(np.median(v)), unit[n]) for d, v in ds.items()} for n, ds in by.items()}


def markdown(rep: dict) -> str:
    lines = [f"# Balance limits, ball {rep.get('ball', 'golf')}, ctl '{rep['ctl']}' kf '{rep['kf']}' (seeds {rep['seeds']}, {rep['wall_s'] / 60:.1f} min)", "",
             "Limit = the largest size survived (ladder ×2, bisected twice); worst / median over the seeds.", "",
             "| ladder | unit | " + " | ".join(("+x", "+y", "-x", "-y")) + " | worst of all |", "|---|---|---|---|---|---|---|"]
    for n, ds in summary(rep).items():
        cells = [f"{fmt_g(ds[d][0])} / {fmt_g(ds[d][1])}" if d in ds else "—" for d in ("+x", "+y", "-x", "-y")]
        lines.append(f"| {n} | {next(iter(ds.values()))[2]} | " + " | ".join(cells) + f" | {fmt_g(min(v[0] for v in ds.values()))} |")
    if rep["rest"]:
        rs = rep["rest"]
        lines += ["", "## Steady error, settling, sensitivity", "",
                  f"- undisturbed ball, rms of the last second: {fmt_g(np.median([r['steady_rms_mm'] for r in rs]))} mm "
                  f"(worst {fmt_g(max(r['steady_rms_mm'] for r in rs))})",
                  "- 60 mm offset settles (to 5 mm, s; median / worst): "
                  f"{fmt_g(np.median([x for r in rs for x in r['offset_settle'] if x is not None]))} / "
                  f"{fmt_g(max((x for r in rs for x in r['offset_settle'] if x is not None), default=None))}", "",
                  "| f Hz | " + " | ".join(str(f) for f in rs[0]["S"]) + " |", "|---|" + "---|" * len(rs[0]["S"]),
                  "| S (median) | " + " | ".join(fmt_g(np.median([r["S"][f] for r in rs]), 2) for f in rs[0]["S"]) + " |"]
    return "\n".join(lines) + "\n"
