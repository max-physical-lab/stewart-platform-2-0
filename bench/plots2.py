"""學術格式圖表（續）：速度、加速、重複性、低速非線性、中途改指令、通訊延遲、極限環。"""
from __future__ import annotations

import numpy as np

from .metrics import CPR, DEG, labeled, rpm, window
from .plots import BASE, TAB, fig_ax, finish, viridis


def f_speed_error(summary, out):
    fig, ax = fig_ax()
    for (b, lbl), c in zip([(BASE, "vFOC 3 A"), ("close_2000", "CLOSE 2 A"), ("open_1500", "OPEN 1.5 A")], TAB):
        r = summary.get(b, {}).get("speed_sweep")
        if r and isinstance(r["result"], list):
            rows = [x for x in r["result"] if x["cmd_rpm"] > 0]
            ax.semilogx([x["cmd_rpm"] for x in rows], [(x["ratio"] - 1) * 100 for x in rows], "o-", color=c,
                        mec="white", mew=0.6, lw=1.5, label=lbl)
    ax.axhline(0, color="k", lw=0.8, ls="--")
    ax.set_ylim(-5, 10)
    finish(fig, ax, out, "f11_speed_error", "F6 steady-state speed error", r"Commanded speed $n_{\mathrm{cmd}}$ (rpm)",
           r"$(n/n_{\mathrm{cmd}}-1)$ (\%)")


def f_speed_osc(summary, out):
    fig, ax = fig_ax()
    series = [("vfoc_1000_P1024-10-0-0", "vFOC 1 A"), ("vfoc_2000_P1024-10-0-0", "vFOC 2 A"), (BASE, "vFOC 3 A"),
              ("close_1000", "CLOSE 1 A"), ("close_2000", "CLOSE 2 A")]
    for (b, lbl), c in zip(series, TAB):
        r = summary.get(b, {}).get("speed_sweep")
        if r and isinstance(r["result"], list):
            rows = sorted([x for x in r["result"] if x["cmd_rpm"] >= 100], key=lambda x: x["cmd_rpm"])
            ax.plot([x["cmd_rpm"] for x in rows], [x["ripple50_sd_rpm"] for x in rows], "o-", color=c, mec="white",
                    mew=0.6, lw=1.5, label=lbl)
    ax.set_yscale("log")
    finish(fig, ax, out, "f12_speed_ripple", "Speed ripple vs. speed", r"Commanded speed $n_{\mathrm{cmd}}$ (rpm)",
           r"Ripple $\sigma_n$, 50 ms window (rpm)", loc="upper left")


def f_speed_trace(docs, out):
    d = docs.get((BASE, "speed_sweep"))
    if not d:
        return
    fig, ax = fig_ax()
    for v, c in zip((1500, 2000, 3000), viridis(3)):
        for _t1, t2, f in labeled(d, "spd:"):
            if int(f[1]) == v:
                tt, pp = window(d, t2 - 0.2, t2)
                n = np.diff(pp) / np.diff(tt) / CPR * 60
                ax.plot((tt[1:] - tt[1]) * 1e3, n / v, color=c, lw=1.2, label=f"{v} rpm")
    ax.axhline(1, color="k", lw=0.8, ls="--")
    ax.set_ylim(0.65, 1.55)
    finish(fig, ax, out, "f13_speed_oscillation", "High-speed oscillation (vFOC 3 A)", r"Time $t$ (ms)",
           r"$n/n_{\mathrm{cmd}}$ (1 ms samples)", loc="upper right", ncol=3, columnspacing=0.8, handlelength=1.2)


def f_accel(docs, summary, out):
    d = docs.get((BASE, "accel"))
    if d:
        fig, ax = fig_ax()
        segs = [(t1, t2, f) for t1, t2, f in labeled(d, "acc:") if abs(int(f[1])) == 1000]
        for (t1, t2, f), c in zip(segs, viridis(len(segs))):
            tt, pp = window(d, t1, t2)
            tv, v = rpm(tt, pp, 0.004)
            ax.plot((tv - t1) * 1e3, np.abs(v), color=c, lw=1.5, label=f"acc {f[2]}")
        ax.set_xscale("log")
        ax.set_xlim(1, 4000)
        finish(fig, ax, out, "f14_accel_profiles", r"F6 start to 1000 rpm", r"Time $t$ (ms)", r"Speed $|n|$ (rpm)",
               loc="upper left")
    fig, ax = fig_ax()
    for (b, lbl), c in zip([(BASE, "vFOC 3 A"), ("close_1000", "CLOSE 1 A"), ("close_2000", "CLOSE 2 A"),
                            ("vfoc_1000_P1024-10-0-0", "vFOC 1 A")], TAB):
        r = summary.get(b, {}).get("accel")
        if r and isinstance(r["result"], list):
            rows = [x for x in r["result"] if x["acc"] and x["mean_rpm_per_s"]]
            ax.loglog([x["nominal_rpm_per_s"] for x in rows], [x["mean_rpm_per_s"] for x in rows], "o", color=c,
                      mec="white", mew=0.6, ms=7, label=lbl)
    lim = np.array([200, 5e4])
    ax.plot(lim, lim, "k--", lw=1.5, label=r"$1/[(256-\mathrm{acc})\cdot 50\,\mu s]$")
    finish(fig, ax, out, "f15_accel_formula", "acc parameter: ramp rate", r"Nominal ramp (rpm/s)",
           r"Measured ramp (rpm/s)", loc="upper left")


REPEAT_GROUPS = {
    "f16_repeatability_pid": ("Repeatability: vFOC PID", [
        ("vfoc_3000_P256-0-0-0", "P256"), ("vfoc_3000_P512-0-0-0", "P512"), ("vfoc_3000_P1024-0-0-0", "P1024"),
        (BASE, "+I10"), ("vfoc_3000_P1024-100-0-0", "+I100"), ("vfoc_3000_P1024-0-270-0", "+D270"),
        ("vfoc_3000_P1024-0-0-320", "+V320"), ("vfoc_3000_P220-100-270-320", "factory")]),
    "f17_repeatability_mode": ("Repeatability: mode / current", [
        ("vfoc_1000_P1024-10-0-0", "V 1A"), ("vfoc_2000_P1024-10-0-0", "V 2A"), (BASE, "V 3A"),
        ("close_1000", "C 1A"), ("close_2000", "C 2A"), ("open_800", "O .8A"), ("open_1500", "O 1.5A"),
        ("open_2000", "O 2A")]),
}


def f_repeat(summary, out):
    for name, (title, series) in REPEAT_GROUPS.items():
        fig, ax = fig_ax()
        sd, rng, names = [], [], []
        for b, lbl in series:
            r = summary.get(b, {}).get("repeat")
            if not (r and isinstance(r["result"], dict)):
                continue
            xs = [x for k, x in r["result"].items() if not k.startswith("_")]
            sd.append(np.mean([x["sd_counts"] for x in xs]) / DEG)
            rng.append(np.max([x["range_counts"] for x in xs]) / DEG)
            names.append(lbl)
        x = np.arange(len(names))
        ax.bar(x, rng, color="tab:blue", alpha=0.35, label="max range")
        ax.bar(x, sd, color="tab:blue", label=r"mean $\sigma$")
        ax.set_xticks(x, names, rotation=60)
        ax.set_yscale("log")
        finish(fig, ax, out, name, title, "", r"Spread (deg)", loc="upper right")


def f_slow(summary, docs, out):
    r = summary.get(BASE, {}).get("slow_ms16_5rpm")
    if not r:
        return
    from .metrics2 import m_slow
    res = m_slow(docs[(BASE, "slow_ms16_5rpm")])
    fig, ax = fig_ax()
    for (dr, x), c in zip(res.items(), TAB):
        ax.plot(x["_angle"], x["_res"], ".", ms=1.5, color=c, label=dr)
    ax.set_xlim(0, 360)
    finish(fig, ax, out, "f18_slow_residual", "Position residual at 5 rpm", r"Rotor angle $\theta$ (deg)",
           r"Residual $\theta-\hat{\theta}$ (deg)", markerscale=6)
    fig, ax = fig_ax()
    x = res.get("fwd")
    if x:
        h = sorted(x["top_harmonics"], key=lambda z: z["per_rev"])
        ax.stem([z["per_rev"] for z in h], [z["amp_deg"] for z in h], basefmt=" ")
    finish(fig, ax, out, "f19_slow_harmonics", "Residual harmonics (5 rpm)", r"Order (cycles/rev)",
           r"Amplitude (deg)", legend=False)


def f_interrupt(docs, out):
    d = docs.get((BASE, "interrupt"))
    if not d:
        return
    fig, ax = fig_ax()
    gos = [(t1, f[1]) for t1, _, f in labeled(d, "int:") if f[2] == "go"]
    for (t1, name), c in zip(gos, TAB):
        tt, pp = window(d, t1, t1 + 2.6)
        ax.plot((tt - t1) * 1e3, (pp - pp[0]) / CPR, color=c, lw=1.5, label=name)
    ax.axvline(300, color="k", lw=0.8, ls="--")
    finish(fig, ax, out, "f20_interrupt", "Re-command at 300 ms", r"Time $t$ (ms)", r"Position (rev)", loc="upper left")


def f_latency(docs, out):
    d = docs.get((BASE, "latency"))
    if not d:
        return
    fr = d["frames"]
    data, j = {}, 0
    for t, h, _lbl in d["sends"]:
        h = h.upper()
        code = h[:2] if h[:2] != "00" else h[2:4]
        while j < len(fr) and fr[j][0] < t:
            j += 1
        k = next((k for k in range(j, min(j + 4, len(fr))) if fr[k][2].startswith(code)), None)
        if k is not None:
            data.setdefault(f"0x{h[:2]}" if h[:2] != "00" else "0x00/83", []).append((fr[k][0] - t) / 1e3)
    fig, ax = fig_ax()
    ax.boxplot(list(data.values()), tick_labels=[k.replace("0x00/83", "00/83") for k in data], widths=0.6,
               showfliers=True, flierprops={"markersize": 3}, medianprops={"color": "tab:blue", "linewidth": 1.5})
    ax.tick_params(axis="x", labelrotation=45)
    finish(fig, ax, out, "f21_latency", "Request-reply round trip", "Command", r"Round trip (ms)", legend=False)


def f_limit_cycle(docs, out):
    fig, ax = fig_ax()
    for (b, lbl), c in zip([("vfoc_1000_P1024-10-0-0", "1 A"), ("vfoc_2000_P1024-10-0-0", "2 A"), (BASE, "3 A")],
                           viridis(3)):
        d = docs.get((b, "static"))
        if d:
            ax.plot(d["t"], (d["p"] - d["p"][0]) / DEG, color=c, lw=1.5, label=f"vFOC {lbl}")
    finish(fig, ax, out, "f22_holding_drift", "Holding at rest", r"Time $t$ (s)", r"$\theta-\theta_0$ (deg)")


def f_min_current(summary, out):
    fig, ax = fig_ax()
    for (b, lbl), c in zip([("vfoc_mincurrent", "vFOC"), ("open_mincurrent", "OPEN")], TAB):
        r = summary.get(b, {}).get("min_current")
        if not (r and isinstance(r["result"], list)):
            continue
        cmds = sorted({x["cmd_rpm"] for x in r["result"]})
        top = max(cmds)
        rows = sorted([x for x in r["result"] if x["cmd_rpm"] == top], key=lambda x: x["ma"])
        ax.plot([x["ma"] for x in rows], [x["rpm"] for x in rows], "o-", color=c, mec="white", mew=0.6, lw=1.5,
                label=f"{lbl}, cmd {top} rpm")
    finish(fig, ax, out, "f23_current_limited_speed", "Speed sustained vs. current", r"Current limit $I$ (mA)",
           r"Sustained speed $n$ (rpm)", loc="upper left")


def f_microstep_slow(summary, out):
    fig, ax = fig_ax()
    for (b, lbl), c in zip([("vfoc_3000_micro", "vFOC 3 A"), ("open_1500_micro", "OPEN 1.5 A")], TAB):
        xs, ys = [], []
        for m in (16, 64, 128):
            r = summary.get(b, {}).get(f"slow_ms{m}_10rpm")
            if r and isinstance(r["result"], dict) and "fwd" in r["result"]:
                xs.append(m)
                ys.append(r["result"]["fwd"]["residual_pp_deg"])
        if xs:
            ax.semilogx(xs, ys, "o-", color=c, mec="white", mew=0.6, lw=1.5, label=lbl, base=2)
    finish(fig, ax, out, "f24_microstep_residual", "Microstep vs. smoothness", "Microstep",
           r"Residual p-p at 10 rpm (deg)", loc="upper right")


def jobs(summary, docs, out):
    return [lambda: f_speed_error(summary, out), lambda: f_speed_osc(summary, out), lambda: f_speed_trace(docs, out),
            lambda: f_accel(docs, summary, out), lambda: f_repeat(summary, out), lambda: f_slow(summary, docs, out),
            lambda: f_interrupt(docs, out), lambda: f_latency(docs, out), lambda: f_limit_cycle(docs, out),
            lambda: f_min_current(summary, out), lambda: f_microstep_slow(summary, out)]
