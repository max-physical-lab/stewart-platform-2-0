"""The current relation's figures (host/analysis/currentsweep.py report), in the project's academic plot style (host/base/plot_style.py), all
against the current: what the holds change by, and for each chirp the following error added and the lag, one curve per frequency. The dotted
lines are the sweep's criteria."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from host.base.plot_style import apply_common_style, create_figure, style_axes

FREQS = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0)  # Hz: the frequencies of a chirp that get a curve


def _new():
    apply_common_style()
    fig, ax, _ = create_figure()
    return fig, ax


def _save(fig, ax, xlabel: str, ylabel: str, path: Path) -> Path:
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    style_axes(ax)
    ax.legend(frameon=False, fontsize="small")
    fig.savefig(path)
    return path


def _against_current(series: list[tuple], ylabel: str, path: Path, common: float | None = None) -> Path:
    """`series`: (label, mA, values, its limit or None), each a curve with its limit dotted in its colour; `common`: a limit of them all."""
    fig, ax = _new()
    for label, ma, values, limit in series:
        (line,) = ax.plot(ma, values, marker=".", label=label)
        if limit is not None:
            ax.axhline(limit, linestyle=":", color=line.get_color(), linewidth=0.8)
    if common is not None:
        ax.axhline(common, linestyle=":", color="0.4", linewidth=0.8)
    ax.invert_xaxis()  # (the sweep goes down: read left to right)
    return _save(fig, ax, "Working current limit (mA)", ylabel, path)


def static_figures(rows: list[dict], criterion: dict, d: Path) -> list[Path]:
    rows = sorted(rows, key=lambda r: r["ma"])
    out = []
    for name, ylabel, keys in (  # (key, label, its criterion or None)
        (
            "static_crank",
            "Crank error while holding (deg)",
            (("leg_deg", "change from the highest", "leg_deg"), ("friction_deg", "below vs above, at home", None)),
        ),
        (
            "static_plate",
            "Plate change while holding (mm)",
            (("err_mm", "mean position", "err_mm"), ("drift_mm", "peak-to-peak growth", "drift_mm")),
        ),
    ):
        series = []
        for key, label, limit in keys:
            pts = [(r["ma"], r[key]) for r in rows if r.get(key) is not None]
            if pts:
                series.append((label, *zip(*pts, strict=True), None if limit is None else criterion[limit]))
        if series:
            out.append(_against_current(series, ylabel, d / f"{name}.png"))
    return out


def dynamic_figures(rows: list[dict], motion: str, band: tuple[float, float], criterion: dict, d: Path) -> list[Path]:
    rows = sorted(rows, key=lambda r: r["ma"])
    freqs = [x for x in FREQS if band[0] <= x <= band[1]]
    ma = [r["ma"] for r in rows]
    added = [(f"{x:g} Hz", ma, [np.interp(x, r["f"], r["added_deg"]) for r in rows], None) for x in freqs]
    lag = [
        (f"{x:g} Hz", ma, [-np.interp(x, r["f"], r["phase_deg"]) / (360.0 * x) * 1000.0 for r in rows], None)
        for x in freqs
    ]
    return [
        _against_current(added, "Following error added (deg)", d / f"{motion}_added_error.png", criterion["track_deg"]),
        _against_current(lag, "Lag behind the command (ms)", d / f"{motion}_lag.png"),
    ]


def figures(report: dict, d: Path) -> list[Path]:
    out = static_figures(report["static"], report["criterion"], d)
    for motion, band in sorted(report["bands"].items()):
        rows = [r for r in report["dynamic"] if r["motion"] == motion]
        if rows:
            out += dynamic_figures(rows, motion, band, report["criterion"], d)
    return out
