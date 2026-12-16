"""The lamp's duty -> picture brightness curve, measured by the machine itself (no hand measuring, no light meter).

    uv run python -m ident.lampcurve sweep [--hub real] [--roi x0,y0,x1,y1] [--passes 2] [--save]   # on the camera's machine, camd and the hub running
    uv run python -m ident.lampcurve analyze DIR [--roi ...] --marks FILE                           # a recording of an earlier sweep, again

**sweep**: the lamp (`light set`, host/machine/light.py: the duty on the G474's PE3) is stepped through LEVELS up and then down, DWELL s each, while camd records
its video (`/record?mode=video`); the hub's answer to each `light set` is the switch (the lamp changes when the command arrives, half the round trip before the
answer). Per level, the frames from SETTLE s after the switch to the next command are the plateau; per plateau: the mean gray (`gray`), the share of saturated pixels
(`sat`), the frame-to-frame noise of the mean (`flicker`, relative), the temporal std of each image row's mean (`banding`, gray: a PWM that the exposure does not
average shows as bands that move from frame to frame, a clean lamp sits at the sensor's noise), and `drift` (last third against first third of the plateau).

What it answers: the curve gray(duty) with the dark level (duty 0), the level where the picture starts to clip (`knee`: the first level with 5 % of the pixels at
250 or more: past it the picture no longer tells how bright the lamp is), the straightness of the curve below it (`linearity`: the largest distance from the line
dark -> last unclipped level, in % of that range) and its exponent (`gamma`: B = duty^gamma by a fit on the unclipped levels from 0.1), the up/down difference
(`hysteresis`, % of the range), the PWM's flicker verdict, and the table brightness -> duty (`lut`, `duty_for`): "how bright" as a share of the unclipped range to
the duty that gives it. **Exposure and gain must not move during the sweep**: camd's camera may be on auto exposure (vision/camd.py: `--exposure-ms` unset), which
compresses the curve and drifts inside a plateau; `drift` and `hysteresis` flag it (a flat curve says so too), and the result is then the pipeline's, not the lamp's.
The figure (CM, bench/plot_style.py) and the curve (a `lampcurve` JSON file) are written beside the recording."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray

from core import paths

Arr = NDArray[np.float64]
LEVELS = (0.0, 0.02, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
DWELL, SETTLE = (
    1.6,
    0.6,
)  # s per level, and the part of it the picture is given to settle (the lamp's switch, the camera's own adaptation)
SAT_GRAY, KNEE_SAT = (
    250,
    0.05,
)  # a pixel at or above SAT_GRAY is clipped; a picture with KNEE_SAT of them no longer measures the lamp
FLAT_GRAY = 8.0  # gray levels dark -> full below which the lamp barely changes the picture
DRIFT_MAX, HYST_MAX = (
    0.01,
    0.03,
)  # a plateau's drift, and the up/down difference, above which the pipeline (auto exposure) is in the curve
BANDING_MIN, BANDING_X = (
    1.0,
    3.0,
)  # banding above max(BANDING_MIN, BANDING_X * the dark level's noise) gray is flicker the camera sees
LUT_STEPS = 21  # brightness 0, 0.05 ... 1


@dataclass(frozen=True)
class Dwell:
    """One level held: the lamp was at `level` from `t_on` (the switch, on the camera's clock) until `t_end` (the next command)."""

    level: float
    pas: str  # "up" or "down"
    t_on: float
    t_end: float


def read_video(d: Path, roi: tuple[int, int, int, int] | None = None) -> tuple[Arr, Arr, Arr]:
    """(mono, rows, sat) of camd's recording `d` (video.avi, rows.jsonl): each frame's stamp, its rows' mean gray (n x H, inside `roi` x0,y0,x1,y1) and its clipped share."""
    from vision.source import VideoSource  # lazy: defers cv2

    mono = np.array([json.loads(x)["mono"] for x in (d / "rows.jsonl").read_text().splitlines()])
    src, rows, sat = VideoSource(str(d / "video.avi"), pace="virtual"), [], []
    try:
        while (got := src.read()) is not None and got.image is not None:
            g = got.image if got.image.ndim == 2 else got.image[..., 0]
            if roi is not None:
                g = g[roi[1] : roi[3], roi[0] : roi[2]]
            rows.append(g.mean(axis=1))
            sat.append(float((g >= SAT_GRAY).mean()))
    finally:
        src.close()
    n = min(len(mono), len(rows))
    return mono[:n], np.array(rows[:n], float), np.array(sat[:n], float)


def plateau(dw: Dwell, mono: Arr, rows: Arr, sat: Arr) -> dict[str, Any] | None:
    """The numbers of one level's settled frames, or None when the recording has fewer than 4 of them."""
    k = (mono >= dw.t_on + SETTLE) & (mono < dw.t_end)
    if k.sum() < 4:
        return None
    r, s = rows[k], sat[k]
    m = r.mean(axis=1)
    third = max(len(m) // 3, 1)
    gray = float(m.mean())
    return {
        "level": dw.level,
        "pass": dw.pas,
        "n": int(k.sum()),
        "gray": gray,
        "sat": float(s.mean()),
        "flicker": float(m.std() / max(gray, 1e-9)),
        "banding": float((r - m[:, None]).std(axis=0).mean()),
        "drift": float(abs(m[-third:].mean() - m[:third].mean()) / max(gray, 1e-9)),
    }


def lut_of(levels: Arr, b: Arr) -> dict[str, list[float]]:
    """brightness -> duty on a grid, from the unclipped levels' brightness (made strictly rising: a plateau that did not rise is the nearest rise)."""
    rising = np.maximum.accumulate(b) + np.arange(len(b)) * 1e-9
    grid = np.linspace(0.0, 1.0, LUT_STEPS)
    return {"brightness": grid.tolist(), "duty": np.interp(grid, rising / rising[-1], levels).tolist()}


def duty_for(curve: dict[str, Any], brightness: float) -> float:
    """The duty that gives `brightness` (0-1 of the unclipped range) by the curve's table."""
    if not 0.0 <= brightness <= 1.0:
        raise ValueError(f"brightness {brightness!r}: 0 <= brightness <= 1")
    lut = curve["lut"]
    return float(np.interp(brightness, lut["brightness"], lut["duty"]))


def fit(levels: list[float], gray: Arr, sats: Arr) -> dict[str, Any]:
    """The curve's shape from the per-level mean gray and clipped share: knee, brightness of the unclipped levels, exponent, straightness, table."""
    clipped = np.flatnonzero(sats >= KNEE_SAT)
    top = int(clipped[0]) - 1 if len(clipped) else len(levels) - 1
    if top < 2:
        raise RuntimeError(
            f"fewer than 3 unclipped levels ({levels[: top + 1]}): lower the lamp's reach or the exposure before measuring"
        )
    lv, g = np.array(levels[: top + 1]), gray[: top + 1]
    b = (g - g[0]) / (g[-1] - g[0]) if g[-1] > g[0] else np.zeros_like(g)
    use = (lv >= 0.1) & (b > 0.02)
    return {
        "knee": float(levels[int(clipped[0])]) if len(clipped) else None,
        "linearity": float(np.abs(b - lv / lv[-1]).max() * 100.0),
        "gamma": float(np.polyfit(np.log(lv[use]), np.log(b[use]), 1)[0]) if use.sum() >= 2 else float("nan"),
        "lut": lut_of(lv, b),
    }


def verdicts(got: list[dict[str, Any]], dark: list[dict[str, Any]], span: float) -> tuple[list[str], float, float]:
    """(flags, banding floor, up/down difference in % of the range): what says the picture is not the lamp's alone."""
    up = {p["level"]: p["gray"] for p in got if p["pass"] == "up"}
    down = {p["level"]: p["gray"] for p in got if p["pass"] == "down"}
    hyst = max((abs(up[x] - down[x]) for x in set(up) & set(down)), default=0.0) / span if span > 0 else 0.0
    drift = max(p["drift"] for p in got)
    floor = float(np.mean([p["banding"] for p in dark]))
    worst = max(got, key=lambda p: p["banding"])
    flags: list[str] = []
    if span < FLAT_GRAY:
        flags.append(
            f"flat: the lamp barely changes the picture ({span:.1f} gray levels dark -> full; auto exposure, or the ROI does not see the lamp)"
        )
    if worst["banding"] > max(BANDING_MIN, BANDING_X * floor):
        flags.append(
            f"flicker: row banding {worst['banding']:.2f} gray at duty {worst['level']:g} (dark level {floor:.2f}): the PWM is seen by the exposure; raise BOARD_LIGHT_PWM_HZ"
        )
    if drift > DRIFT_MAX or hyst > HYST_MAX:
        flags.append(
            f"adapting: a plateau drifts {100 * drift:.1f} %, up/down differ {100 * hyst:.1f} % of the range: exposure or gain moves; fix them before trusting the curve"
        )
    return flags, floor, float(hyst * 100.0)


def analyze(dwells: list[Dwell], mono: Arr, rows: Arr, sat: Arr) -> dict[str, Any]:
    """The curve and its verdicts from a recording (the module docstring)."""
    got = [p for dw in dwells if (p := plateau(dw, mono, rows, sat)) is not None]
    if not got:
        raise RuntimeError("no level has frames in the recording")
    levels = sorted({p["level"] for p in got})
    by = {lv: [p for p in got if p["level"] == lv] for lv in levels}
    gray = np.array([np.mean([p["gray"] for p in by[lv]]) for lv in levels])
    sats = np.array([np.mean([p["sat"] for p in by[lv]]) for lv in levels])
    shape = fit(levels, gray, sats)
    flags, floor, hyst = verdicts(got, by[levels[0]], float(gray[-1] - gray[0]))
    return {
        "levels": got,
        "dark": float(gray[0]),
        "full": float(gray[-1]),
        "hysteresis": hyst,
        "banding_floor": floor,
        "flags": flags,
        **shape,
    }


def lines(c: dict[str, Any]) -> list[str]:
    out = [
        f"dark {c['dark']:.1f}  full {c['full']:.1f} gray   knee {c['knee']}   gamma {c['gamma']:.2f}   linearity {c['linearity']:.1f} %   "
        f"up/down {c['hysteresis']:.1f} %   banding floor {c['banding_floor']:.2f}"
    ]
    out += [
        f"  duty {p['level']:4.2f} {p['pass']:>4}  gray {p['gray']:6.1f}  sat {100 * p['sat']:4.1f} %  banding {p['banding']:.2f}  drift {100 * p['drift']:.1f} %"
        for p in c["levels"]
    ]
    return out + c["flags"] + ([] if c["flags"] else ["flags: none"])


def plot(c: dict[str, Any], path: Path) -> None:
    from bench import plot_style as ps  # lazy: defers matplotlib

    ps.apply_common_style()
    fig, ax, _ = ps.create_figure()
    for pas, mk in (("up", "o"), ("down", "s")):
        pts = sorted((p["level"], p["gray"]) for p in c["levels"] if p["pass"] == pas)
        ax.plot(
            [x for x, _ in pts],
            [y for _, y in pts],
            mk,
            mfc="none" if pas == "down" else "C%d" % (pas == "down"),
            label=pas,
        )
    if c["knee"] is not None:
        ax.axvline(c["knee"], ls="--", lw=1.0, color="k")
    ax.set_xlabel("PWM duty")
    ax.set_ylabel("mean gray level")
    ax.legend(frameon=False)
    ps.style_axes(ax)
    fig.savefig(path)


def marks_to_dwells(marks: list[tuple[float, float, float]]) -> list[Dwell]:
    """Dwells from (level, command sent, answered) of each switch in order: the lamp changed half the round trip after the command; the dwell ends at the next command."""
    out: list[Dwell] = []
    half = len(marks) // 2
    for i, (level, sent, answered) in enumerate(marks):
        end = marks[i + 1][1] if i + 1 < len(marks) else answered + DWELL
        out.append(Dwell(level, "up" if i < half else "down", (sent + answered) / 2, end))
    return out


def sweep(hub: str, roi: tuple[int, int, int, int] | None, passes: int = 2, save: bool = False) -> dict[str, Any]:
    from host.client.api import Client  # lazy: defers aiohttp

    def camd(query: str) -> None:
        urllib.request.urlopen(urllib.request.Request(paths.url("camd") + query, method="POST"), timeout=10).close()

    order = [*LEVELS, *reversed(LEVELS)][: len(LEVELS) * passes]
    name = f"lampcurve-{int(time.time())}"
    marks: list[tuple[float, float, float]] = []
    with Client(paths.url(hub)) as c:
        was = cast("dict[str, float]", c.ask({"type": "light", "action": "get"}))["level"]
        camd(f"/record?name={name}&mode=video&seconds={min(len(order) * DWELL + 6, 120)}")
        try:
            time.sleep(1.0)
            for level in order:
                t0 = time.monotonic()
                c.ask({"type": "light", "action": "set", "level": level})
                marks.append((level, t0, time.monotonic()))
                time.sleep(DWELL - (time.monotonic() - t0))
        finally:
            c.ask({"type": "light", "action": "set", "level": was})
            camd("/stop?mode=video")
    d = paths.board_dir() / name
    (d / "marks.json").write_text(json.dumps(marks))
    return finish(d, marks, roi, save)


def finish(
    d: Path, marks: list[tuple[float, float, float]], roi: tuple[int, int, int, int] | None, save: bool
) -> dict[str, Any]:
    mono, rows, sat = read_video(d, roi)
    curve = analyze(marks_to_dwells(marks), mono, rows, sat)
    curve["roi"] = roi
    (d / "lampcurve.json").write_text(json.dumps(curve, indent=1))
    plot(curve, d / "lampcurve.png")
    if save:
        (paths.state_dir() / "lampcurve.json").write_text(json.dumps(curve, indent=1))
    return curve


def _roi(s: str | None) -> tuple[int, int, int, int] | None:
    if not s:
        return None
    x0, y0, x1, y1 = (int(v) for v in s.split(","))
    return x0, y0, x1, y1


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sweep")
    s.add_argument("--hub", default="real")
    s.add_argument("--passes", type=int, default=2)
    a = sub.add_parser("analyze")
    a.add_argument("dir", type=Path)
    for p in (s, a):
        p.add_argument("--roi", help="x0,y0,x1,y1 px (default: the whole picture)")
        p.add_argument(
            "--save", action="store_true", help="also write the curve to the state directory (a lampcurve JSON file)"
        )
    ns = ap.parse_args()
    if ns.cmd == "sweep":
        curve = sweep(ns.hub, _roi(ns.roi), ns.passes, ns.save)
    else:
        curve = finish(
            ns.dir, [tuple(m) for m in json.loads((ns.dir / "marks.json").read_text())], _roi(ns.roi), ns.save
        )
    print("\n".join(lines(curve)))
    return 2 if any(f.startswith(("flat", "flicker")) for f in curve["flags"]) else 3 if curve["flags"] else 0


if __name__ == "__main__":
    sys.exit(main())
