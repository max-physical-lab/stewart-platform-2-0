"""學術格式圖表（~/files/desktop-misc/學術圖表格式規範.md）：單一 axes、固定物理版面、英文 + LaTeX 單位。
本檔：共用工具 + 步階/追蹤；速度/加速/重複性等在 plots2.py。"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .metrics import DEG, labeled, window  # noqa: E402
from .plot_style import SUMMARY_AXES_STYLE, apply_common_style, create_figure, style_axes  # noqa: E402

apply_common_style()
BASE = "vfoc_3000_P1024-10-0-0"
TAB = [f"tab:{c}" for c in ("blue", "orange", "green", "red", "purple", "brown")]


def viridis(n):
    return [plt.cm.viridis(x) for x in np.linspace(0.0, 0.9, n)]


def label(block: str) -> str:
    """block 名 → 圖例文字。"""
    if block.startswith("vfoc_") and "_P" in block:
        ma, pid = block.split("_")[1], block.split("_P")[1].split("-")
        return rf"vFOC {int(ma) / 1000:g} A, $K_p,K_i,K_d,K_v$={','.join(pid)}"
    mode, ma = block.split("_")[:2]
    return f"{ {'close': 'CLOSE', 'open': 'OPEN'}.get(mode, mode)} {int(ma) / 1000:g} A"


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


def step_trace(d, size, phase="go", sign="1", rep="0"):
    """回傳（ms 自指令, 相對位移 deg）。"""
    for t1, t2, f in labeled(d, "step:"):
        if float(f[1]) == size and f[2] == sign and f[3] == rep and f[4] == phase:
            tt, pp = window(d, t1 - 0.005, t2)
            return (tt - t1) * 1e3, (pp - pp[0]) / DEG
    return None


# ---------------- 步階 ----------------
def f_step_sizes(docs, out):
    d = docs.get((BASE, "steps_3000_acc0"))
    if not d:
        return
    fig, ax = fig_ax()
    sizes = d["meta"]["sizes_deg"]
    for c, size in zip(viridis(len(sizes)), sizes):
        tr = step_trace(d, size)
        if tr:
            ax.plot(tr[0], tr[1] / size, color=c, lw=1.5, label=rf"$\Delta\theta$={size:g}$^\circ$")
    ax.axhline(1, color="k", lw=0.8, ls="--")
    ax.set_xlim(-5, 150)
    finish(fig, ax, out, "f01_step_sizes", "Step response vs. size", r"Time $t$ (ms)",
           r"Normalized position $\theta/\Delta\theta$", loc="lower right")


def _step_compare(docs, out, name, title, series, size=10.0, xlim=(-5, 200)):
    fig, ax = fig_ax()
    for (block, test, lbl), c in zip(series, viridis(len(series)) if name.endswith(("kp", "current")) else TAB):
        d = docs.get((block, test))
        tr = step_trace(d, size) if d else None
        if tr:
            ax.plot(tr[0], tr[1], color=c, lw=1.5, label=lbl)
    ax.axhline(size, color="k", lw=0.8, ls="--")
    ax.set_xlim(*xlim)
    ax.set_ylim(-0.05 * size, 2.3 * size)  # 上方留給圖例，不壓資料
    finish(fig, ax, out, name, title, r"Time $t$ (ms)", r"Position $\theta$ (deg)", loc="upper right",
           ncol=2 if len(series) > 3 else 1, columnspacing=0.8, handlelength=1.2)


def f_steps(docs, out):
    _step_compare(docs, out, "f02_step_kp", r"$10^\circ$ step: $K_p$ (vFOC)",
                  [(f"vfoc_3000_P{k}-0-0-0", "steps", rf"$K_p$={k}") for k in (256, 512, 1024)])
    _step_compare(docs, out, "f03_step_pid_terms", r"$10^\circ$ step: PID terms (vFOC)",
                  [("vfoc_3000_P1024-0-0-0", "steps", r"$K_p$ only"),
                   (BASE, "steps_3000_acc0", r"$+K_i$=10"),
                   ("vfoc_3000_P1024-100-0-0", "steps", r"$+K_i$=100"),
                   ("vfoc_3000_P1024-0-270-0", "steps", r"$+K_d$=270"),
                   ("vfoc_3000_P1024-0-0-320", "steps", r"$+K_v$=320"),
                   ("vfoc_3000_P220-100-270-320", "steps", "factory")], xlim=(-5, 300))
    _step_compare(docs, out, "f04_step_current", r"$10^\circ$ step: current limit (vFOC)",
                  [(f"vfoc_{ma}_P1024-10-0-0", "steps" if ma != 3000 else "steps_3000_acc0", f"{ma / 1000:g} A")
                   for ma in (1000, 2000, 3000)])
    _step_compare(docs, out, "f05_step_modes", r"$10^\circ$ step: control mode",
                  [(BASE, "steps_3000_acc0", "vFOC 3 A"), ("close_1000", "steps", "CLOSE 1 A"),
                   ("close_2000", "steps", "CLOSE 2 A"), ("open_800", "steps", "OPEN 0.8 A"),
                   ("open_1500", "steps", "OPEN 1.5 A"), ("open_2000", "steps", "OPEN 2 A")])
    _step_compare(docs, out, "f06_step_f5_profile", r"$45^\circ$ step: F5 speed / acc",
                  [(BASE, "steps_3000_acc0", "3000 rpm, acc 0"), (BASE, "steps_1000_acc0", "1000 rpm, acc 0"),
                   (BASE, "steps_300_acc0", "300 rpm, acc 0"), (BASE, "steps_3000_acc240", "3000 rpm, acc 240")],
                  size=45.0, xlim=(-5, 300))


def f_overshoot(summary, out):
    fig, ax = fig_ax()
    blocks = [(BASE, "steps_3000_acc0", "vFOC 3 A"), ("vfoc_3000_P220-100-270-320", "steps", "vFOC factory"),
              ("close_2000", "steps", "CLOSE 2 A"), ("open_1500", "steps", "OPEN 1.5 A")]
    for (b, t, lbl), c in zip(blocks, TAB):
        r = summary.get(b, {}).get(t)
        if not r or not isinstance(r["result"], list):
            continue
        rows = [x for x in r["result"] if x["phase"] == "go"]
        sizes = sorted({x["nominal_deg"] for x in rows})
        ov = [np.median([x["overshoot_pct"] for x in rows if x["nominal_deg"] == s]) for s in sizes]
        ax.semilogx(sizes, ov, "o-", color=c, mec="white", mew=0.6, lw=1.5, label=lbl)
    finish(fig, ax, out, "f07_overshoot_vs_size", "Overshoot vs. step size", r"Step size $\Delta\theta$ (deg)",
           r"Overshoot (\%)", loc="upper left")


# ---------------- 追蹤（頻率響應）----------------
TRACK_SERIES = [(BASE, r"$K_p,K_i$=1024,10"), ("vfoc_3000_P1024-0-0-320", r"$K_p,K_v$=1024,320"),
                ("vfoc_3000_P256-0-0-0", r"$K_p$=256"), ("vfoc_3000_P220-100-270-320", "factory"),
                ("close_2000", "CLOSE 2 A")]


def _track_rows(summary, block):
    r = summary.get(block, {}).get("track")
    if not r or not isinstance(r["result"], list):
        return []
    return sorted([x for x in r["result"] if x["amp_deg"] == 10], key=lambda x: x["freq_hz"])


def f_track(summary, out):
    for name, key, ylabel, title, tf in [
        ("f08_track_gain", "gain", r"Gain $|\theta/\theta_{\mathrm{cmd}}|$ (dB)", r"F5 tracking: gain ($\pm10^\circ$)",
         lambda g: 20 * np.log10(g)),
        ("f09_track_phase", "phase_deg", r"Phase $\angle(\theta/\theta_{\mathrm{cmd}})$ (deg)",
         r"F5 tracking: phase ($\pm10^\circ$)", lambda p: p),
        ("f10_track_delay", "delay_ms", r"Equivalent delay $\tau$ (ms)", "F5 tracking: delay", lambda p: p),
    ]:
        fig, ax = fig_ax()
        for (b, lbl), c in zip(TRACK_SERIES, TAB):
            rows = _track_rows(summary, b)
            if rows:
                ax.semilogx([x["freq_hz"] for x in rows], [tf(x[key]) for x in rows], "o-", color=c, mec="white",
                            mew=0.6, lw=1.5, label=lbl)
        finish(fig, ax, out, name, title, r"Frequency $f$ (Hz)", ylabel)


def render_all(summary, docs, out: Path):
    from . import plots2
    for old in out.glob("*.png"):
        old.unlink()
    jobs = [lambda: f_step_sizes(docs, out), lambda: f_steps(docs, out), lambda: f_overshoot(summary, out),
            lambda: f_track(summary, out)] + plots2.jobs(summary, docs, out)
    for fn in jobs:
        try:
            fn()
        except Exception as e:  # 單張失敗不影響其他
            print("plot failed:", repr(e))
