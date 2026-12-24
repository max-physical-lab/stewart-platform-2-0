"""The figures of bench/ballrun.py: what one run was asked and what the ball did, its distance to its target, where the detector misses, and, over several runs, the whole session with
the host's stalls, every goal step and every push. A `Run` is what they are drawn from."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from host.base.tracking import RAIL_MM

STYLE_STEPS = ("-", "--", ":")


class Lag(NamedTuple):
    """The age of the command the plate was following, per tick: s since the first frame, ms, and the most the law allows (None: not kept)."""

    t: np.ndarray
    ms: np.ndarray
    allowed: float | None


@dataclass
class Run:
    """One run's analysed samples (seen frames only): `t0` the first frame's host time (s), `ts` s since it, `r` mm from the target in force;
    `doc` bench/ballrun.py's report of it (pushes, steps, outside_s, stalls); `lag`, where the tape kept it."""

    name: str
    t0: float
    ts: np.ndarray
    r: np.ndarray
    doc: dict[str, Any]
    lag: Lag | None = None

    @property
    def label(self) -> str:
        """`bal-<tag>-hold-1` as "hold 1"."""
        return self.name.split("-", 2)[-1].replace("-", " ")


def _plt() -> Any:
    import matplotlib  # lazy: matplotlib (the plots only)

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from bench.plot_style import apply_common_style  # lazy: matplotlib (the plots only)

    apply_common_style()
    return plt


def _sheet(**layout: float) -> tuple[Any, Any]:
    """A figure and its axes in the shared layout (bench/plot_style.py)."""
    _plt()
    from bench.plot_style import FigureLayout, create_figure  # lazy: matplotlib (the plots only)

    fig, ax, _ = create_figure(FigureLayout(**layout), dpi=300)
    return fig, ax


def _finish(
    fig: Any, ax: Any, xlabel: str, ylabel: str, keys: list[tuple[str, dict[str, Any]]], path: Path, **legend: Any
) -> None:
    """Grid, labels and a legend of line samples `keys` (name, line style), saved and closed."""
    plt = _plt()
    from matplotlib.lines import Line2D

    from bench.plot_style import style_axes  # lazy: matplotlib (the plots only)

    style_axes(ax, grid=True)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.legend(
        handles=[Line2D([], [], label=name, **style) for name, style in keys], frameon=False, fontsize=11, **legend
    )
    fig.savefig(path, dpi=300)
    plt.close(fig)


def gapped(t: np.ndarray, y: np.ndarray, max_gap: float = 0.1) -> tuple[np.ndarray, np.ndarray]:
    """NaN where no frame saw the ball for longer than max_gap, so no line is drawn across it."""
    i = np.flatnonzero(np.diff(t) > max_gap) + 1
    return np.insert(t, i, t[i] - 1e-6), np.insert(y, i, np.nan)


def asked(t: np.ndarray, xy: np.ndarray, goals: np.ndarray, pushed: list[tuple[float, float]], path: Path) -> None:
    """One run: where the ball was to be (`goals`, mm) and where it was, along each axis of the plate; a dotted line where a push of the machine's own
    began (`pushed`: s on the clock of `t`, mm/s), with the speed it was to give the ball."""
    plt = _plt()
    from bench.plot_style import style_axes  # lazy: matplotlib (the plots only)

    fig = plt.figure(figsize=(10.0, 5.6))
    ts, last = t - t[0], None
    for k, name in enumerate("xy"):
        ax = last = fig.add_axes((0.08, 0.54 - 0.41 * k, 0.88, 0.38), sharex=last)
        ax.plot(ts, goals[:, k], color="0.35", lw=1.2, ls="--", label="asked")
        ax.plot(*gapped(ts[np.isfinite(xy[:, k])], xy[np.isfinite(xy[:, k]), k]), color="#1f4e79", lw=1.3, label="ball")
        ax.set_ylim(-140, 140)
        ax.set_ylabel(f"plate {name} (mm)")
        ax.tick_params(labelbottom=k == 1)
        style_axes(ax, grid=True)
        for when, speed in pushed:
            ax.axvline(when - t[0], color="#c0504d", lw=0.9, ls=":")
            if k == 0:
                ax.annotate(
                    f"{speed:.0f} mm/s", (when - t[0], 116), xytext=(3, 0), textcoords="offset points", fontsize=9
                )
    assert last is not None
    last.set_xlim(0, ts[-1])
    last.set_xlabel("time (s)")
    fig.axes[0].legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False, fontsize=11)
    fig.savefig(path, dpi=300)
    plt.close(fig)


def followed(xy: np.ndarray, goals: np.ndarray, path: Path) -> None:
    """One run along a path, seen from above: the path (`goals`, mm) and the ball over it, inside the rail."""
    plt = _plt()
    from matplotlib.patches import Circle

    from bench.plot_style import style_axes  # lazy: matplotlib (the plots only)

    fig = plt.figure(figsize=(6.4, 6.6))
    ax = fig.add_axes((0.14, 0.1, 0.82, 0.8))
    ax.plot(*goals.T, color="0.35", lw=1.2, ls="--", label="path")
    ax.plot(*xy.T, color="#1f4e79", lw=1.0, alpha=0.8, label="ball")
    ax.add_patch(Circle((0, 0), RAIL_MM, fill=False, color="#c0504d", lw=1.0, label="ball at the rail"))
    ax.set_aspect("equal")
    ax.set_xlim(-130, 130)
    ax.set_ylim(-130, 130)
    ax.set_xlabel("plate x (mm)")
    ax.set_ylabel("plate y (mm)")
    style_axes(ax, grid=True)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, frameon=False, fontsize=11)
    fig.savefig(path, dpi=300)
    plt.close(fig)


def distance(t: np.ndarray, r: np.ndarray, tilt: np.ndarray, doc: dict, path: Path, lag: Lag | None = None) -> None:
    """One run: the ball's distance from its target and the plate's tilt; a number at each push, a dotted line where the target moved. Below, on the
    same time, the age of the command the plate was following and the most the law allows (`lag`; None: the tape kept none, and no panel)."""
    plt = _plt()
    ts = t - t[0]
    if lag is None:
        fig = plt.figure(figsize=(10.0, 4.35))
        ax = fig.add_axes((0.08, 0.18, 0.84, 0.72))
    else:
        fig = plt.figure(figsize=(10.0, 6.4))
        ax = fig.add_axes((0.08, 0.44, 0.84, 0.51))
        _lag_panel(fig.add_axes((0.08, 0.11, 0.84, 0.24)), lag, float(ts[-1]))
    ax.plot(ts, r, color="#1f4e79", lw=1.4, label="ball distance from target")
    for n, p in enumerate(doc["pushes"], 1):
        ax.annotate(f"{n}", (p["t_s"] + 0.3, min(p["peak_mm"] + 6, 150)), ha="center", fontsize=10)
    for move in doc.get("steps", {}).get("each", []):
        ax.axvline(move["t_s"], color="0.45", lw=0.7, ls=":")
    if doc.get("outside_s"):
        ax.plot(
            doc["outside_s"],
            np.full(len(doc["outside_s"]), 150.0),
            marker="v",
            ms=5,
            color="black",
            ls="none",
            label="outside force",
        )
    ax.set_xlim(0, ts[-1])
    ax.set_ylim(0, 160)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("distance (mm)")
    bx = ax.twinx()
    bx.plot(ts, tilt, color="#c0504d", lw=0.8, alpha=0.6, label="plate tilt")
    bx.set_ylim(0, 2.6 * max(12.0, float(np.nanmax(tilt))))
    bx.set_ylabel("tilt (deg)")
    (h1, l1), (h2, l2) = ax.get_legend_handles_labels(), bx.get_legend_handles_labels()
    ax.legend([*h1, *h2], [*l1, *l2], loc="upper left", frameon=False, fontsize=10)
    fig.savefig(path, dpi=300)
    plt.close(fig)


def lag_scale(peak: float, allowed: float | None) -> tuple[float, bool]:
    """(the top of the lag's axis in ms, whether the most the law allows is on it) for the oldest command of a run: the scale is the measured lag's,
    so that its changes can be read, and the limit is a line only once the lag came to within half of it."""
    if allowed is None or peak <= allowed / 2:
        return 1.4 * max(peak, 5.0), False
    return 1.4 * max(peak, allowed), True


def oldest(t: np.ndarray, ms: np.ndarray, every: float = 0.1) -> tuple[np.ndarray, np.ndarray]:
    """The oldest age in each `every` seconds (an age falls to 0 at each command and grows to the next, over a hundred times a second: drawn
    whole it is a block of colour), at the time it had; a stretch without a sample has none."""
    k = np.floor(t / every).astype(int)
    last = np.lexsort((ms, k))[np.append(np.flatnonzero(np.diff(k)), len(k) - 1)]
    return t[last], ms[last]


def _lag_panel(ax: Any, lag: Lag, end: float) -> None:
    top, near = lag_scale(float(lag.ms.max()), lag.allowed)
    said = "oldest command the plate followed, each 0.1 s"
    if lag.allowed is not None and not near:
        said += f" (allowed: {lag.allowed:.0f} ms, above this scale)"
    ax.plot(*gapped(*oldest(lag.t, lag.ms), 0.25), color="#1f4e79", lw=1.0, label=said)
    if near:
        ax.axhline(lag.allowed, color="0.3", ls="--", lw=1.0, label=f"allowed: {lag.allowed:.0f} ms")
    ax.set_xlim(0, end)
    ax.set_ylim(0, top)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("lag (ms)")
    ax.legend(loc="upper left", frameon=False, fontsize=10, ncol=2)


def session(runs: list[Run], same_clock: bool, path: Path) -> None:
    """Every run on one time axis (the hub's clock when one hub ran them all, else one after another), with outside force and host stalls."""
    fig, ax = _sheet(ax_width=11.0, ax_height=3.2, margin_left=0.9, margin_bottom=1.1)
    first, end = min(r.t0 for r in runs), -5.0
    for run in runs:
        start = run.t0 - first if same_clock else end + 5.0
        last = float(run.ts[-1]) if len(run.ts) else 0.0  # (a run whose camera never saw the ball)
        end = start + last
        ax.plot(
            *gapped(start + run.ts, run.r),
            color="tab:orange" if run.doc.get("steps", {}).get("n") else "tab:blue",
            lw=0.9,
        )
        ax.text(start + last / 2, 156, run.label, ha="center", va="top", fontsize=10)
        out = run.doc.get("outside_s", [])
        ax.plot(start + np.asarray(out, float), np.full(len(out), 138.0), marker="v", ms=5, color="black", ls="none")
        for stall in run.doc.get("stalls", []):
            if stall["kind"] == "fault" or (stall["ms"] or 0) >= 100:
                ax.axvline(
                    start + stall["t_s"], color="tab:red", lw=1.6 if stall["kind"] == "fault" else 0.8, alpha=0.6
                )
    ax.set_xlim(-5, end + 8)
    ax.set_ylim(0, 160)
    keys: list[tuple[str, dict[str, Any]]] = [
        ("centre hold", {"color": "tab:blue"}),
        ("goal steps", {"color": "tab:orange"}),
        ("outside force", {"color": "black", "marker": "v", "ls": "none"}),
        ("host stall of 100 ms or more, or fault", {"color": "tab:red"}),
    ]
    _finish(
        fig, ax, "time (s)", "ball to target (mm)", keys, path, loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=4
    )


def steps(runs: list[Run], tol_mm: float, path: Path) -> None:
    """Every goal step aligned at the change: one colour a run, grey once something outside has pushed the ball."""
    fig, ax = _sheet()
    colors = _plt().get_cmap("tab10")
    keys: list[tuple[str, dict[str, Any]]] = []
    shown = [r for r in runs if r.doc.get("steps", {}).get("each")]
    many = len(shown) > 6  # (a legend line a run would cover the curves, #1018)
    if many:
        keys.append((f"{len(shown)} runs", {"color": colors(0)}))
    for k, run in enumerate(shown):
        each, color = run.doc["steps"]["each"], colors(0 if many else k % 10)
        if not many:
            keys.append((run.label, {"color": color}))
        for n, step in enumerate(each):
            until = each[n + 1]["t_s"] if n + 1 < len(each) else float(run.ts[-1])
            m = (run.ts >= step["t_s"]) & (run.ts < until)
            x, r = run.ts[m] - step["t_s"], run.r[m]
            hit = np.inf if step["outside_at_s"] is None else step["outside_at_s"]
            _part(ax, x, r, x <= hit, ls=STYLE_STEPS[n % 3], color=color, lw=1.2, zorder=2)
            _part(ax, x, r, x > hit, ls=STYLE_STEPS[n % 3], color="0.75", lw=0.7, zorder=1)
    ax.axhline(tol_mm, color="0.3", ls="--", lw=1.0)
    ax.set_xlim(left=0)
    ax.set_ylim(0, 150)
    keys += [("after outside force", {"color": "0.75"}), (f"{tol_mm:.0f} mm", {"color": "0.3", "ls": "--"})]
    _finish(fig, ax, "time since the target moved (s)", "ball to new target (mm)", keys, path, loc="upper right")


def _part(ax: Any, x: np.ndarray, y: np.ndarray, mask: np.ndarray, **style: Any) -> None:
    if mask.any():
        ax.plot(*gapped(x[mask], y[mask]), **style)


def recoveries(runs: list[Run], rest_mm: float, path: Path) -> None:
    """Every push aligned at its start, each up to the next push or target move; red where no frame saw the ball for over 0.1 s of it."""
    fig, ax = _sheet()
    for run in runs:
        cuts = [e["t_s"] for e in run.doc["pushes"] + run.doc.get("steps", {}).get("each", [])]
        for p in run.doc["pushes"]:
            end = min([c for c in cuts if c > p["t_s"]] + [p["t_s"] + 2.0])
            m = (run.ts >= p["t_s"] - 0.2) & (run.ts < end)
            x = run.ts[m] - p["t_s"]
            lost = float(np.diff(x[x >= 0]).max(initial=0.0)) > 0.1
            ax.plot(*gapped(x, run.r[m]), color="tab:red" if lost else "tab:blue", lw=1.0, alpha=0.7)
    ax.axhline(rest_mm, color="0.3", ls="--", lw=1.0)
    ax.set_xlim(-0.2, 2.0)
    ax.set_ylim(0, 160)
    keys: list[tuple[str, dict[str, Any]]] = [
        ("seen throughout", {"color": "tab:blue"}),
        ("camera lost the ball", {"color": "tab:red"}),
        (f"{rest_mm:.0f} mm", {"color": "0.3", "ls": "--"}),
    ]
    _finish(
        fig, ax, "time since the push passed the far mark (s)", "ball to target (mm)", keys, path, loc="upper right"
    )


def miss_map(seen: list[tuple[np.ndarray, np.ndarray]], path: Path, radius_mm: float) -> None:
    """Where on the plate the detector misses: the share of frames without a sighting per 20 mm cell, from (placed positions, seen) of runs."""
    plt = _plt()
    from matplotlib.patches import Circle

    xy = np.concatenate([p for p, _ in seen])
    hit = np.concatenate([s for _, s in seen])
    ok = np.isfinite(xy[:, 0])
    edges = np.arange(-radius_mm, radius_mm + 20.0, 20.0)
    total = np.histogram2d(xy[ok, 0], xy[ok, 1], bins=(edges, edges))[0]
    missed = np.histogram2d(xy[ok & ~hit, 0], xy[ok & ~hit, 1], bins=(edges, edges))[0]
    share = np.where(total >= 20, missed / np.maximum(total, 1), np.nan)  # (under 20 frames: too few to say)
    fig = plt.figure(figsize=(5.4, 4.6))
    ax = fig.add_axes((0.17, 0.12, 0.66, 0.82))
    mesh = ax.pcolormesh(edges, edges, 100 * share.T, cmap="magma_r", vmin=0, vmax=100)
    ax.add_patch(Circle((0, 0), radius_mm, fill=False, color="0.3", lw=0.8))
    ax.set_aspect("equal")
    ax.set_xlabel("plate x (mm)")
    ax.set_ylabel("plate y (mm)")
    fig.colorbar(mesh, cax=fig.add_axes((0.85, 0.12, 0.03, 0.82)), label="frames without a sighting (%)")
    fig.savefig(path, dpi=200)
    plt.close(fig)
