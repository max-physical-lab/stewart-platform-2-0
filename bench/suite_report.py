"""Analysis and figures for one bench-lab run (design/out/bench-lab/<id>): tracking error, delay and speed ripple against the
analytic reference, all on the G474's clock (sample board time minus the stream's board t0), so host jitter is not in it."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np

from .lab_measure import local_fit
from .lab_trajectory import reference

ROOT = Path(__file__).resolve().parent.parent / "design" / "out" / "bench-lab"


def load(run_id: str) -> dict:
    d = ROOT / run_id
    man = json.loads((d / "manifest.json").read_text())
    ev = [json.loads(line) for line in gzip.open(d / "events.jsonl.gz", "rt")]
    start = next((e for e in ev if e["kind"] == "stream_started"), None)
    stats = next((e for e in reversed(ev) if e["kind"] == "stream_stats"), {})
    samples = [e for e in ev if e["kind"] == "sample" and e.get("angle") is not None and "position_board_us" in e]
    return {"id": run_id, "man": man, "cfg": man["meta"]["config"], "ratio": man["meta"]["ratio"], "start": start, "stats": stats, "samples": samples}


def analyze(run: dict) -> dict:
    cfg, ratio = run["cfg"], run["ratio"]
    out = {"id": run["id"], "status": run["man"]["status"], "n_samples": len(run["samples"])}
    if run["start"] is None or len(run["samples"]) < 20:
        return out | {"ok": False}
    t0 = run["start"]["board_t0_us"]
    t = np.array([(s["position_board_us"] - t0) / 1e6 for s in run["samples"]])
    a = np.array([s["angle"] for s in run["samples"]])
    grid = np.linspace(0, cfg["duration"], 4001)
    ref = np.array([reference(x, cfg)[0] for x in grid])
    vref_deg = np.array([reference(x, cfg)[1] for x in grid])
    aref = np.array([reference(x, cfg)[2] for x in grid])

    def err(shift):
        return a - np.interp(t - shift, grid, ref)

    shifts = np.arange(-0.005, 0.030, 0.0005)
    rms = [np.sqrt(np.mean(err(x) ** 2)) for x in shifts]
    tau = float(shifts[int(np.argmin(rms))])
    e0 = err(0.0)
    tm, _, v, _ = local_fit(t, a)  # speed from a local quadratic fit (60 ms window): neighbour differences carry the drive's 1 ms reply-tick noise
    ok = np.ones(len(v), dtype=bool)
    vr = np.interp(tm - tau, grid, vref_deg)
    ripple = (v - vr)[ok]
    k = ratio / 6.0  # output deg/s -> motor RPM
    st = run["stats"]
    w = (st.get("wire") or {}).get("b1", {})
    return out | {"ok": True, "t": t, "angle": a, "e0": e0, "tm": tm, "v": v, "vr": vr, "grid": grid, "ref": ref, "vref_grid": vref_deg,
                  "profile": cfg["profile"], "amp": cfg["amplitude"], "omega": cfg["omega"], "omega_end": cfg["omega_end"],
                  "hz": cfg["hz"], "lead_ms": cfg.get("lead", 0.0) * 1e3,
                  "peak_rpm_ref": float(np.abs(vref_deg).max() * k), "peak_acc_ref": float(np.abs(aref).max()),
                  "peak_rpm_meas": float(np.abs(v[ok]).max() * k), "err_rms": float(np.sqrt(np.mean(e0**2))), "err_max": float(np.abs(e0).max()),
                  "err_rms_fit": float(min(rms)), "delay_ms": tau * 1e3, "ripple_rms_rpm": float(np.sqrt(np.mean(ripple**2)) * k),
                  "ripple_rel": float(np.sqrt(np.mean(ripple**2)) / max(np.sqrt(np.mean(vr[ok] ** 2)), 1e-9)),
                  "read_dt_ms": float(np.median(np.diff(t)) * 1e3), "board_std_us": st.get("lat_std_us"), "wire_std_us": w.get("std_us"),
                  "wire_max_us": w.get("max_us"), "underruns": st.get("underruns"), "tec_max": st.get("tec_max")}


def plot_run(res: dict, path: Path) -> None:
    import matplotlib.pyplot as plt

    from .plot_style import apply_common_style, style_axes

    apply_common_style()
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.0, 6.0), dpi=200, sharex=True)
    k = 16 / 6.0
    ax1.plot(res["t"], res["e0"], color="tab:blue", lw=1.2)
    ax1.set_ylabel(r"$\theta-\theta_{\mathrm{ref}}$ (deg)")
    ax1.set_title(f"{res['profile']}  $A$={res['amp']:g} deg, $\\omega$={res['omega']:g} to {res['omega_end']:g} rad/s, {res['hz']:g} Hz, lead {res['lead_ms']:g} ms", fontsize=12)
    ax2.plot(res["grid"], res["vref_grid"] * k, "--", color="tab:orange", lw=1.5, label="reference")
    ax2.plot(res["tm"], res["v"] * k, color="tab:blue", lw=1.0, label="position difference")
    ax2.set_ylabel("motor speed (RPM)")
    ax2.set_xlabel("time (s)")
    ax2.legend(loc="upper right")
    for ax in (ax1, ax2):
        style_axes(ax, grid=True)
    fig.subplots_adjust(left=0.13, right=0.97, top=0.93, bottom=0.1, hspace=0.12)
    fig.savefig(path, dpi=300)
    plt.close(fig)


def summary_plots(results: list[dict], out: Path) -> None:
    import matplotlib.pyplot as plt

    from .plot_style import apply_common_style, style_axes

    apply_common_style()
    ok = [r for r in results if r.get("ok")]
    base = [r for r in ok if r["lead_ms"] == 0 and r["hz"] == 500]
    fig, axs = plt.subplots(1, 3, figsize=(15, 4.6), dpi=200)
    ax = axs[0]
    for r in base:
        ax.scatter(r["peak_rpm_ref"], r["err_rms"], s=60, label=r["name"])
    ax.axvline(3000, color="tab:red", ls="--", lw=1.2)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("peak reference speed (motor RPM)")
    ax.set_ylabel("tracking error rms (deg out)")
    ax.legend(fontsize=7, ncol=2)
    ax = axs[1]
    for b, c in (("mid_300deg", "tab:blue"), ("fast_1000deg", "tab:orange")):
        pts = sorted([(r["lead_ms"], r["err_rms"]) for r in ok if r["name"] == b or r["name"].startswith("lead") and r["name"].endswith(b)])
        ax.plot(*zip(*pts), "o-", color=c, label=b) if pts else None
    ax.set_xlabel("reference lead (ms)")
    ax.set_ylabel("tracking error rms (deg out)")
    ax.set_yscale("log")
    ax.legend()
    ax = axs[2]
    pts = sorted([(r["hz"], r["err_rms"]) for r in ok if r["name"] in ("mid_300deg",) or r["name"].startswith("hz")])
    if pts:
        ax.plot(*zip(*pts), "o-", color="tab:green")
    ax.set_xlabel("command rate (Hz)")
    ax.set_ylabel("tracking error rms (deg out), mid_300deg")
    for a in axs:
        style_axes(a, grid=True)
    fig.subplots_adjust(left=0.06, right=0.99, bottom=0.15, top=0.95, wspace=0.28)
    fig.savefig(out / "summary.png", dpi=300)
    plt.close(fig)


if __name__ == "__main__":
    import sys

    d = Path(sys.argv[1])
    summary_plots(json.loads((d / "summary.json").read_text()), d)
