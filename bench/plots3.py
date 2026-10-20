"""保護實驗圖（學術格式）：PYTHONPATH=. uv run python -m bench.plots3 <results_dir>"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from .metrics import CPR, load, rpm
from .metrics3 import SPEED_GAIN, fit_trip, states, trips
from .plots import TAB, fig_ax, finish

RUNAWAY = [("f6_unprotected", "0x9D off"), ("f6_9d_manual", r"300 ms, $180^\circ$"), ("f6_9d_tight", r"150 ms, $30^\circ$")]
F5 = [("f5_unprotected", "0x9D off"), ("f5_9d_tight", r"150 ms, $30^\circ$")]


def _t_go(d):
    return next(t for t, _, lbl in d["cmds"] if lbl.startswith(("rw:F6go", "rw:F5go")))


def _cmd_lines(ax, d, t_go):
    first = True
    for t, _, lbl in d["cmds"]:
        if lbl in ("rw:restore", "rw:release"):
            ax.axvline(t - t_go, color="0.4", lw=0.8, ls=":", label="3 A, 0x3D" if first else None)
            first = False


def runaway_figs(docs, out, series, names, title, locs=("upper left", "upper left")):
    fig, ax = fig_ax()
    fig2, ax2 = fig_ax()
    for (name, lbl), c in zip(series, TAB):
        d = docs.get(name)
        if not d:
            continue
        tg = _t_go(d)
        ax.plot(d["t"] - tg, (d["p"] - d["p"][0]) / CPR, color=c, lw=1.5, label=lbl)
        tv, v = rpm(d["t"], d["p"], 0.01)
        ax2.plot(tv - tg, v / 1e3, color=c, lw=1.2, label=lbl)
    ref = docs.get(series[0][0])
    if ref:
        for a in (ax, ax2):
            _cmd_lines(a, ref, _t_go(ref))
    for a in (ax, ax2):
        a.set_xlim(-0.2, 6.0)
    finish(fig, ax, out, names[0], f"{title}: position", r"Time since command $t$ (s)",
           r"Shaft position $\theta$ (rev)", loc=locs[0])
    finish(fig2, ax2, out, names[1], f"{title}: speed", r"Time since command $t$ (s)",
           r"Shaft speed $\omega$ ($10^3$ rpm)", loc=locs[1])


def _trip_rows(docs):
    return [x for n in ("criterion_stuck", "e_scan", "w_scan") if n in docs for x in trips(docs[n])]


def trip_figs(docs, out):
    rows = _trip_rows(docs)
    if not rows:
        return
    f = fit_trip(rows)
    model = lambda r, w, e, K, u, c: (e / (K * r / 60 * SPEED_GAIN) + u * w + c) * 1e3  # noqa: E731
    # E 掃描：60 rpm、W=1
    fig, ax = fig_ax()
    pts = [x for x in rows if x[0] == 60 and x[1] == 1]
    ax.plot([x[2] / 28000 * 360 for x in pts], [x[3] * 1e3 for x in pts], "o", color=TAB[0], mec="white", mew=0.6,
            label="measured")
    ee = np.linspace(0, 380, 50) * 28000 / 360
    ax.plot(ee / 28000 * 360, model(60, 1, ee, 28000, 0.015, 0), "--", color="k", lw=1.2,
            label=r"manual: $28000=360^\circ$, 15 ms")
    ax.plot(ee / 28000 * 360, model(60, 1, ee, f["K"], f["unit_s"], f["offset_s"]), "-", color=TAB[1], lw=1.5,
            label=rf"fit: ${f['K']:.0f}=360^\circ$, {f['unit_s'] * 1e3:.1f} ms")
    finish(fig, ax, out, "p05_trip_vs_threshold", "0x9D trip time vs. threshold",
           r"Threshold $E$ (deg, manual units)", r"Trip time $t_{\mathrm{trip}}$ (ms)", loc="upper left")
    # W 掃描：120 rpm、E=10°
    fig, ax = fig_ax()
    pts = [x for x in rows if x[0] == 120 and x[2] == 778]
    ax.plot([x[1] for x in pts], [x[3] * 1e3 for x in pts], "o", color=TAB[0], mec="white", mew=0.6, label="measured")
    ww = np.linspace(0, 70, 50)
    ax.plot(ww, model(120, ww, 778, 28000, 0.015, 0), "--", color="k", lw=1.2, label="manual: 15 ms / unit")
    ax.plot(ww, model(120, ww, 778, f["K"], f["unit_s"], f["offset_s"]), "-", color=TAB[1], lw=1.5,
            label=rf"fit: {f['unit_s'] * 1e3:.1f} ms / unit")
    finish(fig, ax, out, "p06_trip_vs_window", "0x9D trip time vs. window",
           r"Window $W$ (units)", r"Trip time $t_{\mathrm{trip}}$ (ms)", loc="upper left")


def _latencies(d, prefix):
    fr = sorted(d["frames"])
    rt = np.array([t for t, _, h in fr if h.upper().startswith("32")])
    ph, out = None, {}
    for t, h, lbl in sorted(d["sends"]):
        if lbl.startswith(prefix) and lbl.count(":") == 1:
            ph = lbl.split(":")[1]
        if h.startswith("32") and ph:
            k = np.searchsorted(rt, t, side="right")
            if k < len(rt):
                out.setdefault(ph, []).append((rt[k] - t) / 1e3)
    return out


LAT_SETS = [("backlog", "bl:", "A", "5 ms timeout, 5 queued", {"base": "base", "after_inject": "+5 queued",
                                                               "after_pause": "after pause"}),
            ("drain_check_v1_timeout20", "dc:", "B", "20 ms timeout + drain", {"base": "base", "after_9d": "after 9D",
                                                                             "after_release": "after 3D"}),
            ("drain_check", "dc:", "C", "outstanding counter", {"base": "base", "after_9d": "after 9D",
                                                                "after_release": "after 3D"})]


def latency_fig(docs, out):
    fig, ax = fig_ax()
    ticks = []
    for (name, prefix, tag, desc, phases), c in zip(LAT_SETS, (TAB[3], TAB[1], TAB[0])):
        if name not in docs:
            continue
        lat = _latencies(docs[name], prefix)
        first = True
        for ph, short in phases.items():
            v = np.array(lat.get(ph, []))
            i = len(ticks)
            ticks.append(f"{tag}: {short}")
            x = i + np.random.default_rng(i).uniform(-0.18, 0.18, len(v))
            ax.plot(x, v, "o", ms=3, color=c, alpha=0.7, label=f"{tag}: {desc}" if first else None)
            first = False
    ax.set_xticks(range(len(ticks)))
    ax.set_xticklabels(ticks, rotation=40, ha="right", fontsize=11)
    ax.set_ylim(0, 12.5)  # 上方留給圖例
    finish(fig, ax, out, "p07_reply_latency", "Reply latency under 1 kHz polling", "",
           r"Reply latency (ms)", loc="upper left")


def decay_fig(docs, out):
    d = docs.get("err39_decay")
    if not d:
        return
    e = np.array(states(d).get("err39", []), float).reshape(-1, 2)
    fig, ax = fig_ax()
    for (t0, lbl), c in zip([(t, lbl) for t, _, lbl in d["cmds"] if lbl.endswith(":hold")], TAB):
        m = (e[:, 0] > t0) & (e[:, 0] < t0 + 6.0)
        ki = lbl.split(":")[1][2:]
        ax.plot(e[m, 0] - t0, e[m, 1] / 51200 * 360, "-", color=c, lw=1.5, label=rf"$K_i$={ki}")
    ax.axhline(0, color="k", lw=0.8, ls="--")
    finish(fig, ax, out, "p08_err39_decay", r"Residual 0x39 at rest ($K_p$=1024)", r"Time at rest $t$ (s)",
           r"Target $-$ actual $e_{\mathrm{0x39}}$ (deg)", loc="upper right")


def main(root_dir: str):
    root = Path(root_dir)
    out = root / "plots"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    docs = {f.name.removesuffix(".json.gz"): load(f) for f in sorted((root / "raw").glob("*.json.gz"))}
    runaway_figs(docs, out, RUNAWAY, ("p01_f6_position", "p02_f6_speed"), "F6 runaway")
    runaway_figs(docs, out, F5, ("p03_f5_position", "p04_f5_speed"), "F5 runaway",
                 ("center right", "upper right"))
    trip_figs(docs, out)
    latency_fig(docs, out)
    decay_fig(docs, out)


if __name__ == "__main__":
    main(sys.argv[1])
