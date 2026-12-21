"""學術格式圖表（~/files/desktop-misc/學術圖表格式規範.md）的共用工具：TAB、fig_ax、finish。
單一 axes、固定物理版面、英文 + LaTeX 單位；evals/plots.py 的圖都經這裡出。"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from host.base.plot_style import SUMMARY_AXES_STYLE, apply_common_style, create_figure, style_axes

apply_common_style()
TAB = [f"tab:{c}" for c in ("blue", "orange", "green", "red", "purple", "brown")]


def fig_ax():
    fig, ax, _ = create_figure(dpi=300)
    return fig, ax


def finish(fig, ax, out: Path, name: str, title: str, xlabel: str, ylabel: str, legend=True, **leg):
    style_axes(ax, axis_style=SUMMARY_AXES_STYLE, grid=True)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if legend and ax.get_legend_handles_labels()[0]:
        ax.legend(frameon=True, framealpha=0.85, **({"loc": "best"} | leg))
    fig.savefig(out / f"{name}.png", dpi=300)
    plt.close(fig)
