"""Figure for bench.limits output: the usable (control, observe) region and the wire ceiling."""
import json
import sys
from pathlib import Path

import numpy as np


def main(path: Path) -> None:
    import matplotlib.pyplot as plt

    from .plot_style import apply_common_style, style_axes

    d = json.loads(path.read_text())
    apply_common_style()
    fig, axs = plt.subplots(1, 2, figsize=(12, 4.8), dpi=200)
    ax = axs[0]
    for hz in sorted({r["cmd_hz"] for r in d["region"]}):
        pts = [(r["read_hz_set"], r["reply_hz"]) for r in d["region"] if r["cmd_hz"] == hz and r["read_hz_set"]]
        ax.plot(*zip(*pts), "o-", label=f"F5 {hz:g} Hz")
    x = np.array([0, 450])
    ax.plot(x, x, "k:", lw=1, label="no loss")
    ax.set_xlabel("requested reads (1/s)")
    ax.set_ylabel("replies received (1/s)")
    ax.legend(fontsize=9)
    ax = axs[1]
    b = d["bus"]
    ax.plot([r["cmd_hz"] for r in b], [r["wire_hz"] for r in b], "o-", color="tab:blue", label="F5 frames on the wire")
    ax.plot([0, 5000], [0, 5000], "k:", lw=1)
    ax.axhline(1005, color="tab:red", ls="--", lw=1.4, label="drive service (1005 frames/s)")
    ax.set_xlabel("F5 commanded (1/s)")
    ax.set_ylabel("measured (1/s)")
    ax.legend(fontsize=9)
    for a in axs:
        style_axes(a, grid=True)
    fig.subplots_adjust(left=0.08, right=0.98, bottom=0.14, top=0.96, wspace=0.22)
    fig.savefig(path.with_suffix(".png"), dpi=300)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
