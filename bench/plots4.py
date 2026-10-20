"""匯流排/同步實驗圖（學術格式）：PYTHONPATH=. uv run python -m bench.plots4 <results_dir>"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from .metrics import load, rpm
from .metrics4 import raw, service_table
from .plots import TAB, fig_ax, finish


def service_fig(root, out):
    f = root / "raw" / "service.json.gz"
    if not f.exists():
        return
    tab = service_table(raw(f))
    fig, ax = fig_ax()
    names = {"other_id": "to another ID", "own_silent": "own ID, silent (F6 stop)", "own_reply": "own ID, replying (0x30)"}
    for (kind, lbl), c in zip(names.items(), TAB):
        ks = sorted(k for kd, k in tab if kd == kind)
        med = [np.median(tab[(kind, k)]["lat_ms"]) for k in ks]
        lo = [np.percentile(tab[(kind, k)]["lat_ms"], 10) for k in ks]
        hi = [np.percentile(tab[(kind, k)]["lat_ms"], 90) for k in ks]
        ax.errorbar(ks, med, yerr=[np.subtract(med, lo), np.subtract(hi, med)], fmt="o-", color=c, mec="white",
                    mew=0.6, lw=1.5, capsize=3, label=lbl)
    ax.set_ylim(0, 8.5)  # 上方留給圖例
    finish(fig, ax, out, "b01_service_latency", "Query latency vs. frames sent ahead",
           r"Frames sent back-to-back before query $k$", r"0x32 reply latency (ms)", loc="upper left")


def timed_fig(root, out):
    f = root / "raw" / "timed_f6.json.gz"
    if not f.exists():
        return
    d = load(f)
    tv, v = rpm(d["t"], d["p"], 0.005)
    fig, ax = fig_ax()
    cm = [(t, lbl) for t, _, lbl in d["cmds"] if lbl.startswith("tf:")]
    for (t0, lbl), c in zip(cm, TAB):
        _, r, acc, t10 = lbl.split(":")
        m = (tv >= t0 - 0.05) & (tv < t0 + 1.2)
        ax.plot((tv[m] - t0) * 1e3, v[m], color=c, lw=1.5, label=f"{r} rpm, acc {acc}, {int(t10) * 10} ms")
        ax.axvline(int(t10) * 10, color=c, lw=0.8, ls="--")
    ax.set_xlim(-30, 700)
    ax.set_ylim(-80, 560)
    finish(fig, ax, out, "b02_timed_f6", "Timed F6: run time includes ramps", r"Time since command $t$ (ms)",
           r"Shaft speed $\omega$ (rpm)", loc="upper right")


def sync_fig(root, out):
    f = root / "raw" / "sync.json.gz"
    if not f.exists():
        return
    d = load(f)
    cm = {lbl: t for t, _, lbl in d["cmds"]}
    t0 = cm["sy:C:F6_buffered"]
    tv, v = rpm(d["t"], d["p"], 0.01)
    m = (tv >= t0 - 0.1) & (tv < cm["sy:C:trigger_stop"] + 0.4)
    fig, ax = fig_ax()
    ax.plot(tv[m] - t0, v[m], color=TAB[0], lw=1.5, label="shaft speed")
    stop_t = next(t for t, _, lbl in d["cmds"] if lbl == "F6stop" and t > cm["sy:C:trigger_run"])
    for (t, lbl), c in zip([(cm["sy:C:F6_buffered"], "F6 100 rpm (held)"), (cm["sy:C:trigger_run"], "0x4B trigger"),
                            (stop_t, "F6 stop (held!)"), (cm["sy:C:F7"], "F7"),
                            (cm["sy:C:trigger_stop"], "0x4B trigger")], TAB[1:] + TAB[:1]):
        ax.axvline(t - t0, color=c, lw=1.0, ls="--", label=lbl)
    ax.set_ylim(-10, 300)
    finish(fig, ax, out, "b03_sync_stop_held", "Sync mode holds the F6 stop", r"Time $t$ (s)",
           r"Shaft speed $\omega$ (rpm)", loc="upper right", fontsize=11)


def main(root_dir: str):
    root = Path(root_dir)
    out = root / "plots"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    service_fig(root, out)
    timed_fig(root, out)
    sync_fig(root, out)


if __name__ == "__main__":
    main(sys.argv[1])
