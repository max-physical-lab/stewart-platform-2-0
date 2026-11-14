"""Figures for bench.tune output: read-rate effect and the lead x acceleration-feed-forward map.

    uv run python -m bench.tune_plot docs/hardware/servo42d-tuning-20261114"""
import json
import sys
from pathlib import Path

import numpy as np


def main(d: Path) -> None:
    import matplotlib.pyplot as plt

    from .plot_style import apply_common_style, style_axes

    apply_common_style()
    A = [r for r in json.loads((d / "A.json").read_text()) if r["tag"].startswith("A_rd")]
    fig, axs = plt.subplots(1, 2, figsize=(10, 4), dpi=200)
    for nm, key, ax in (("slow", "err_rms", axs[0]), ("fast", "err_rms", axs[0])):
        rows = sorted((r for r in A if r["tag"].endswith(nm) and r["status"] == "completed"), key=lambda r: r["rd"])
        ax.plot([r["rd"] for r in rows], [r[key] for r in rows], "o-", label=f"{nm}: " + ("5 deg, w=3" if nm == "slow" else "100 deg, w=6 (glitchy firmware: err includes 2 s spikes)"))
    axs[0].set_yscale("log"); axs[0].set_xlabel("read rate (Hz)"); axs[0].set_ylabel("tracking error rms (deg, output)"); axs[0].legend(fontsize=7)
    A2 = json.loads((d / "A2.json").read_text())
    for rd in (250, 400, 500):
        r = [x for x in A2 if x["rd"] == rd]
        axs[1].scatter([rd] * len(r), [x["err_rms"] for x in r], c="C0")
    axs[1].set_xlabel("read rate (Hz)"); axs[1].set_ylabel("error rms, fast sine, glitch-free (deg)")
    for ax in axs:
        style_axes(ax)
    fig.tight_layout(); fig.savefig(d / "fig_read_rate.png"); plt.close(fig)
    B = json.loads((d / "B.json").read_text())
    fig, axs = plt.subplots(1, 2, figsize=(10, 4), dpi=200)
    leads, ffs = sorted({r["lead"] for r in B}), sorted({r["ff"] for r in B})
    for ax, nm, title in zip(axs, ("fast", "hard"), ("100 deg, w=6 (1600 RPM)", "150 deg, w=5 (2000 RPM)")):
        z = np.array([[next(r["err_rms"] for r in B if r["tag"] == f"B_{nm}_L{L}_F{f}") for f in ffs] for L in leads])
        ax.imshow(z, origin="lower", aspect="auto", cmap="viridis_r")
        ax.set_xticks(range(len(ffs)), [f"{f:g}" for f in ffs]); ax.set_yticks(range(len(leads)), [f"{L:g}" for L in leads])
        for i in range(len(leads)):
            for j in range(len(ffs)):
                ax.text(j, i, f"{z[i, j]:.2f}", ha="center", va="center", color="w", fontsize=8)
        ax.set_xlabel("acceleration feed-forward (ms$^2$)"); ax.set_ylabel("reference lead (ms)"); ax.set_title(title, fontsize=10)
    fig.tight_layout(); fig.savefig(d / "fig_lead_ff.png"); plt.close(fig)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
