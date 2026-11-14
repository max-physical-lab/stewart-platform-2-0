"""Several drives at once on one bus through the board-timed stream (firmware stream.c: `A id,id,id period speed read_div`).

    uv run python -m bench.multi_tune <grid> OUT.json [--ids 4,5,6]      grid: first | rate | lead
Stop bench.jog first (exclusive port). Each drive plays the same sine; the board interleaves the F5s (period/n apart) and asks every drive for
0x31 right after its F5 (read_div). Rows: per-drive tracking error, read rate and gaps, board TEC/underruns, bus load estimate.
Raw replies of each run go to design/out/multi-tune/<tag>.npz (board time, counts per drive, targets)."""
from __future__ import annotations

import argparse
import glob
import json
import math
import time
from pathlib import Path

import numpy as np

from .jog import Rig
from .lab_measure import local_fit
from .lab_trajectory import reference
from .servo import F5_MAX_SPEED

RAW = Path(__file__).resolve().parent.parent / "design" / "out" / "multi-tune"
FRAME_US = {"f5": 240, "req": 140, "reply": 240}  # worst-case wire time at 500 kbit/s (8 data bytes / 2 data bytes, stuffing included)
FAST = {"profile": "sine", "amplitude": 40.0, "omega": 6.0, "omega_end": 6.0, "duration": 6.0, "rise": 0.5, "fall": 0.5}


def grid(name: str):
    """(tag, kwargs) rows: hz = per-drive F5 rate, div = a read every div-th F5 of each drive, lead ms."""
    if name == "first":
        yield "first_400_1", {"hz": 400, "div": 1}
    elif name == "rate":
        for hz in (250, 333, 400, 500):
            for div in (1, 2):
                yield f"R_{hz}_{div}", {"hz": hz, "div": div}
    elif name == "lead":
        for lead in (2.5, 3.5, 4.5, 6.0):
            yield f"L_{lead}", {"hz": 400, "div": 1, "lead": lead}
    elif name == "rel":  # TEC events are random: repeat each configuration (amp deg = motion size; 5 deg is nearly standing still)
        for rep in range(3):
            for hz, div, lead in ((400, 1, 2.5), (333, 1, 4.0), (250, 1, 4.0), (400, 2, 2.5)):
                yield f"E_{hz}_{div}_{rep}", {"hz": hz, "div": div, "lead": lead}
            yield f"E_still_{rep}", {"hz": 400, "div": 1, "lead": 2.5, "amp": 5.0}
    else:
        raise SystemExit(f"unknown grid {name}")


def enable(rig: Rig, cid: int):
    for _ in range(6):
        t = rig.lab.begin("manual")
        if t is None:
            raise SystemExit("device busy")
        try:
            rig._act(cid, "enable", None, t)
        finally:
            rig.lab.finish(t)
        time.sleep(0.4)
        v = rig.servos[cid].rpm()
        if v is not None and abs(v) <= 1:
            return
    raise SystemExit(f"ID{cid} will not stand still")


def ref_at(t: float, ref: dict) -> tuple:
    return reference(t + ref.get("tshift", 0.0), ref)


def run(rig: Rig, ids: list[int], tag: str, cfg: dict, hz=400.0, div=1, lead=3.5, stagger=0.0, ma=3000) -> dict:
    br, n = rig.br, len(ids)
    for cid in ids:
        enable(rig, cid)
        t = rig.lab.begin("manual")
        if t is None:
            raise SystemExit("device busy")
        try:
            rig._act(cid, "current", ma, t)  # not saved: the flash value is back at the next power-up
        finally:
            rig.lab.finish(t)
    period = round(1e6 / hz)
    total = int(cfg["duration"] * 1e6 / period) + 1
    centers = [rig.deg(rig.servos[c].require_pos() + rig.off[c]) for c in ids]
    refs = [{**cfg, "center": c, "tshift": stagger * j * 2 * math.pi / cfg["omega"] / n} for j, c in enumerate(centers)]  # stagger 1: phases spread over one period
    targets = [rig.axis(ref_at((k + j / n) * period / 1e6 + lead / 1e3, refs[j])[0]) - rig.off[ids[j]] for k in range(total) for j in range(n)]  # send order
    lookahead = max(6, min(600, int(0.15e6 / period))) * n
    br.stream_arm(ids, period, F5_MAX_SPEED, div)
    sent = 0
    while sent < min(len(targets), lookahead):
        _, took = br.stream_push(targets[sent:sent + 12])
        sent += took
        if not took:
            break
    seq = br.frame_seq()
    t0_board = br.stream_go()
    t0 = time.monotonic() + 0.003
    rows: dict[int, list] = {c: [] for c in ids}  # cid -> (board_us, counts)
    enabled: dict[int, bool | None] = {c: None for c in ids}
    lost, polled, stats, reason = 0, 0.0, {}, "completed"
    try:
        while time.monotonic() - t0 < cfg["duration"] + 0.05:
            now = time.monotonic()
            ahead = sent / n - (now - t0) * 1e6 / period
            if sent < len(targets) and ahead < lookahead / n:
                _, took = br.stream_push(targets[sent:sent + 12])
                sent += took
                if sent >= len(targets):
                    br.stream_end()
                if took:
                    continue
            frames, new = br.frames_after(seq, 0.01)
            lost += (new - seq) - len(frames)
            seq = new
            for t, fid, fd in frames:
                if fid in rows and len(fd) == 8 and fd[0] == 0x31:
                    rows[fid].append((t, int.from_bytes(fd[1:7], "big", signed=True)))
                elif fid in enabled and fd[:1] == b"\x3a" and len(fd) >= 3:
                    enabled[fid] = fd[1] == 1
            if now - polled > 0.5:
                polled = now
                stats = br.stream_stats()
                if stats.get("tripped"):
                    reason = "board stopped the stream: host fell behind"
                    break
                if any(v is False for v in enabled.values()):
                    reason = f"a drive reports disabled: {enabled}"
                    break
    except Exception as exc:
        reason = f"error: {exc}"
    finally:
        stats = br.stream_stop()
        buses = br.bus_states(0.2)
        for cid in ids:
            rig.brake(rig.servos[cid])
            rig.synced[cid] = False
    row = {"tag": tag, "ids": ids, "hz": hz, "div": div, "lead": lead, "stagger": stagger, "ma": ma, "status": reason, "lost_lines": lost, "tec": stats.get("tec_max"), "rec": stats.get("rec_max"),
           "under": stats.get("underruns"), "refused": stats.get("refused"), "aborts": stats.get("aborts"), "bus": buses[0] if buses else None}
    # wire load: per drive per tick one F5, plus a request and a reply when read
    load = n * hz * (FRAME_US["f5"] + ((FRAME_US["req"] + FRAME_US["reply"]) / div if div else 0)) / 1e6
    row["bus_load_worst_case"] = round(load, 3)
    RAW.mkdir(parents=True, exist_ok=True)
    save = {"t0_board_us": t0_board, "ids": ids, "hz": hz, "div": div, "lead": lead, "targets": np.array(targets)}
    for j, c in enumerate(ids):
        d = np.array(rows[c], dtype=np.int64).reshape(-1, 2)
        save[f"t{c}"], save[f"p{c}"] = d[:, 0], d[:, 1]
        row[f"id{c}"] = per_drive(rig, c, d, refs[j], t0_board, cfg)
    np.savez_compressed(RAW / f"{tag}.npz", **save)
    print(json.dumps(row), flush=True)
    return row


def per_drive(rig: Rig, cid: int, d: np.ndarray, ref: dict, t0_board: int, cfg: dict) -> dict:
    if len(d) < 30:
        return {"n": len(d)}
    t = (d[:, 0] - t0_board) / 1e6
    a = np.array([rig.deg(int(p) + rig.off[cid]) for p in d[:, 1]])
    grid = np.linspace(0, cfg["duration"], 4001)
    r = np.array([ref_at(x, ref)[0] for x in grid])

    def err(s):
        return a - np.interp(t - s, grid, r)

    shifts = np.arange(-0.005, 0.030, 0.0005)
    rms = [float(np.sqrt(np.mean(err(s) ** 2))) for s in shifts]
    e0 = err(0.0)
    tm, _, v, _ = local_fit(t, a)
    vr = np.interp(tm, grid, np.array([ref_at(x, ref)[1] for x in grid]))
    k = rig.ratio / 6.0
    gaps = np.diff(t) * 1e3
    return {"n": len(d), "read_hz": round(len(d) / cfg["duration"], 1), "gap_med_ms": round(float(np.median(gaps)), 3), "gap_max_ms": round(float(gaps.max()), 2),
            "err_rms": round(float(np.sqrt(np.mean(e0**2))), 4), "err_max": round(float(np.abs(e0).max()), 3), "fit": round(min(rms), 4),
            "delay_ms": round(float(shifts[int(np.argmin(rms))] * 1e3), 2), "ripple_rpm": round(float(np.sqrt(np.mean((v - vr) ** 2)) * k), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("grid")
    ap.add_argument("out")
    ap.add_argument("--ids", default="4,5,6")
    a = ap.parse_args()
    ids = [int(x) for x in a.ids.split(",")]
    rig = Rig((sorted(glob.glob("/dev/cu.usbmodem*")) or [""])[0], 16.0)
    if rig.br.error:
        raise SystemExit(rig.br.error)
    rig.scan()
    if not set(ids) <= set(rig.servos):
        raise SystemExit(f"missing drives: {sorted(set(ids) - set(rig.servos))}")
    rows = []
    for tag, kw in grid(a.grid):
        amp = kw.pop("amp", FAST["amplitude"])
        rows.append(run(rig, ids, tag, {**FAST, "amplitude": amp}, **kw))
        json.dump(rows, open(a.out, "w"), indent=1)
    rig.stop_all()


if __name__ == "__main__":
    main()
