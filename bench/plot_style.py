"""Shared academic Matplotlib styling for research figures.

來源：~/files/desktop-misc/學術圖表格式規範.md（字體依規範用 Computer Modern；
參考實作 nikon-p900-re/.../plot_style.py 用的是 Times New Roman，與規範不符，此處以規範為準）。

The layout is specified in physical inches and axes are placed explicitly so
the saved figure does not depend on ``tight_layout`` heuristics.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import matplotlib as mpl
import matplotlib.pyplot as plt


_STYLE_APPLIED = False


@dataclass(frozen=True)
class FigureLayout:
    """Physical axes geometry and margins in inches.

    The default produces a 5.2 x 4.35 inch figure without a colorbar and a
    5.6 x 4.35 inch figure with one.
    """

    ax_width: float = 4.0
    ax_height: float = 3.0
    margin_left: float = 0.8
    margin_right: float = 0.4
    margin_bottom: float = 0.8
    margin_top: float = 0.55
    pad: float = 0.15
    colorbar_width: float = 0.25

    @property
    def width(self) -> float:
        return self.margin_left + self.ax_width + self.margin_right

    @property
    def height(self) -> float:
        return self.margin_bottom + self.ax_height + self.margin_top


SUMMARY_AXES_STYLE: dict[str, Any] = {
    "major_length": 6.0,
    "major_width": 1.2,
    "minor_length": 3.0,
    "minor_width": 0.8,
    "spine_width": 1.2,
}


DISTRIBUTION_AXES_STYLE: dict[str, Any] = {
    "major_length": 4.0,
    "major_width": 1.44,
    "minor_length": 2.0,
    "minor_width": 0.72,
    "spine_width": 1.44,
}


def apply_common_style() -> None:
    """Apply the project-wide rcParams once per process."""

    global _STYLE_APPLIED
    if _STYLE_APPLIED:
        return
    mpl.rcParams.update(
        {
            "font.family": "serif",
            "font.serif": ["cmr10"],
            "mathtext.fontset": "cm",
            "axes.formatter.use_mathtext": True,  # cmr10 沒有 unicode minus
            "axes.unicode_minus": False,
            "font.size": 14,
            "axes.titlesize": 20,
            "axes.titleweight": "normal",
            "axes.labelsize": 18,
            "axes.linewidth": 1.2,
            "legend.fontsize": 14,
            "xtick.labelsize": 14,
            "ytick.labelsize": 14,
            "xtick.direction": "in",
            "ytick.direction": "in",
            "xtick.top": True,
            "ytick.right": True,
            "xtick.minor.visible": True,
            "ytick.minor.visible": True,
            "axes.grid": False,
            "axes.facecolor": "white",
            "figure.facecolor": "white",
            "savefig.facecolor": "white",
            "figure.dpi": 140,
            "image.cmap": "viridis",
            "savefig.dpi": 300,
        }
    )
    _STYLE_APPLIED = True


def style_axes(
    ax: mpl.axes.Axes,
    *,
    axis_style: Mapping[str, Any] | None = None,
    grid: bool | Mapping[str, Any] = False,
) -> mpl.axes.Axes:
    """Apply inward ticks, minor ticks, labels, spines, and optional grid."""

    style = dict(SUMMARY_AXES_STYLE if axis_style is None else axis_style)
    major_length = float(style["major_length"])
    major_width = float(style["major_width"])
    minor_length = float(style["minor_length"])
    minor_width = float(style["minor_width"])
    spine_width = float(style["spine_width"])

    ax.minorticks_on()
    ax.tick_params(
        axis="both",
        which="major",
        direction="in",
        top=True,
        right=True,
        length=major_length,
        width=major_width,
    )
    ax.tick_params(
        axis="both",
        which="minor",
        direction="in",
        top=True,
        right=True,
        length=minor_length,
        width=minor_width,
    )
    for spine in ax.spines.values():
        spine.set_linewidth(spine_width)

    if grid:
        grid_style = {"linestyle": "--", "alpha": 0.3, "linewidth": 0.6}
        if isinstance(grid, Mapping):
            grid_style.update(grid)
        ax.grid(True, which="major", **grid_style)
    else:
        ax.grid(False)
    return ax


def create_figure(
    layout: FigureLayout | None = None,
    *,
    include_colorbar: bool = False,
    dpi: int = 300,
) -> tuple[mpl.figure.Figure, mpl.axes.Axes, mpl.axes.Axes | None]:
    """Create a fixed-size figure and explicitly positioned axes."""

    layout = layout or FigureLayout()
    colorbar_extra = layout.pad + layout.colorbar_width if include_colorbar else 0.0
    figure_width = layout.width + colorbar_extra
    figure_height = layout.height
    if layout.ax_width <= 0 or layout.ax_height <= 0:
        raise ValueError("FigureLayout leaves no positive area for the axes")

    fig = plt.figure(figsize=(figure_width, figure_height), dpi=dpi)
    ax = fig.add_axes(
        [
            layout.margin_left / figure_width,
            layout.margin_bottom / figure_height,
            layout.ax_width / figure_width,
            layout.ax_height / figure_height,
        ]
    )
    cax: mpl.axes.Axes | None = None
    if include_colorbar:
        cax = fig.add_axes(
            [
                (layout.margin_left + layout.ax_width + layout.pad) / figure_width,
                layout.margin_bottom / figure_height,
                layout.colorbar_width / figure_width,
                layout.ax_height / figure_height,
            ]
        )
    return fig, ax, cax


def style_colorbar(
    ax: mpl.axes.Axes,
    *,
    axis_style: Mapping[str, Any] | None = None,
) -> mpl.axes.Axes:
    """Apply the shared inward tick treatment to a colorbar axis."""

    style = dict(SUMMARY_AXES_STYLE if axis_style is None else axis_style)
    ax.tick_params(
        axis="y",
        which="major",
        direction="in",
        length=float(style["major_length"]),
        width=float(style["major_width"]),
    )
    ax.tick_params(
        axis="y",
        which="minor",
        direction="in",
        length=float(style["minor_length"]),
        width=float(style["minor_width"]),
    )
    ax.minorticks_on()
    for spine in ax.spines.values():
        spine.set_linewidth(float(style["spine_width"]))
    return ax


__all__ = [
    "FigureLayout",
    "DISTRIBUTION_AXES_STYLE",
    "SUMMARY_AXES_STYLE",
    "apply_common_style",
    "create_figure",
    "style_axes",
    "style_colorbar",
]
