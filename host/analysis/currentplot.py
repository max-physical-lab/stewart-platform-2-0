"""The figures of a current sweep's report (host/analysis/currentsweep.py), in the project's academic plot style (bench/plot_style.py)."""

from __future__ import annotations

from pathlib import Path

from bench.plot_style import apply_common_style, create_figure, style_axes


def _figure(rows: list[dict], series: tuple, ylabel: str, limit: float | None, path: Path) -> Path:
    apply_common_style()
    fig, ax, _ = create_figure()
    for key, label, marker in series:
        pts = [(r["ma"], r[key]) for r in rows if r.get(key) is not None]
        if pts:
            ax.plot(*zip(*pts, strict=True), marker=marker, label=label)
    if limit is not None:
        ax.axhline(limit, linestyle="--", color="0.4", linewidth=1.0, label="sag limit")
    ax.set_xlabel("Working current limit (mA)")
    ax.set_ylabel(ylabel)
    ax.invert_xaxis()  # (the sweep goes down: read left to right)
    style_axes(ax)
    ax.legend(frameon=False)
    fig.savefig(path)
    return path


def figures(report: dict, d: Path) -> list[Path]:
    rows, crit = report["levels"], report["criterion"]
    return [
        _figure(
            rows,
            (("leg_deg", "change from 3000 mA, holds", "o"), ("lag_deg", "change from 3000 mA, moving", "s")),
            "Largest leg error (deg)",
            crit["leg_deg"],
            d / "leg_error.png",
        ),
        _figure(
            rows, (("err_mm", "plate offset change", "o"), ("drift_mm", "drift while holding", "^")), "Plate error (mm)", crit["err_mm"], d / "plate_error.png"
        ),
    ]
