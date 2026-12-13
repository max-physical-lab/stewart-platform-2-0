"""The current relation's figures (host/analysis/currentsweep.py report), in the project's academic plot style (bench/plot_style.py): the holds
against the current; the response to the command and its phase against frequency, and the following error against the torque needed, one curve
per current."""

from __future__ import annotations

from pathlib import Path

from bench.plot_style import apply_common_style, create_figure, style_axes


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


def static_figure(rows: list[dict], path: Path) -> Path:
    fig, ax = _new()
    for key, label, marker in (("leg_err_deg", "largest leg error", "o"), ("friction_deg", "below vs above, at home", "s")):
        pts = [(r["ma"], r[key]) for r in rows if r.get(key) is not None]
        if pts:
            ax.plot(*zip(*pts, strict=True), marker=marker, label=label)
    ax.invert_xaxis()  # (the sweep goes down: read left to right)
    return _save(fig, ax, "Working current limit (mA)", "Crank error while holding (deg)", path)


def _curves(rows: list[dict]) -> list[tuple[dict, tuple]]:
    """Each level's row with its colour, the highest current darkest."""
    from matplotlib import colormaps  # lazy: with the style's own import of matplotlib

    levels = sorted({r["ma"] for r in rows}, reverse=True)
    cmap = colormaps["viridis"]
    return [(r, cmap(0.9 * levels.index(r["ma"]) / max(1, len(levels) - 1))) for r in rows]


def response_figures(rows: list[dict], motion: str, d: Path) -> list[Path]:
    out = []
    for key, label, name in (("gain", "Read / command amplitude", "gain"), ("phase_deg", "Phase (deg)", "phase")):
        fig, ax = _new()
        for r, color in _curves(rows):
            ax.plot(r["response"]["f"], r["response"][key], color=color, label=f"{r['ma']} mA")
        out.append(_save(fig, ax, "Frequency (Hz)", label, d / f"{motion}_{name}.png"))
    fig, ax = _new()
    for r, color in _curves(rows):
        pts = sorted((p["torque_mNm"], p["err_deg"]) for p in r["points"])
        if pts:
            ax.plot(*zip(*pts, strict=True), color=color, marker=".", label=f"{r['ma']} mA")
    out.append(_save(fig, ax, "Motor torque needed, model (mN m)", "Following error, rms (deg)", d / f"{motion}_error_torque.png"))
    return out


def figures(report: dict, d: Path) -> list[Path]:
    out = [static_figure(report["static"], d / "static_error.png")]
    for motion in sorted({r["motion"] for r in report["dynamic"]}):
        out += response_figures([r for r in report["dynamic"] if r["motion"] == motion], motion, d)
    return out
