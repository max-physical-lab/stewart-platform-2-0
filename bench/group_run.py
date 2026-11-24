"""Several drives at once through the board-timed stream (firmware stream.c: `a <ids> <period> <speed> <read_div>`).

The same reference plays on each drive (optionally phase-staggered); the board interleaves the F5s period/n apart and asks the drive for
0x31 right after its F5 (every read_div-th). Frames reach only the bus the drive last answered on, so two buses of three drives each carry
half of this traffic each. Used by the lab page (lab_group.py) and by multi_tune. Raw replies are kept per drive as (board_us, counts)."""
from __future__ import annotations

import math
import time
from threading import Event
from typing import TYPE_CHECKING, Callable

import numpy as np

from .lab_measure import local_fit
from .lab_trajectory import reference
from .servo import F5_MAX_SPEED

if TYPE_CHECKING:
    from .jog import Rig

FRAME_US = {"f5": 240, "req": 140, "reply": 240}  # worst-case wire time at 500 kbit/s (8 data bytes / 2 data bytes, stuffing included)


def ref_at(t: float, ref: dict) -> tuple:
    return reference(t, ref)


def bus_load(n_per_bus: int, hz: float, div: int) -> float:
    """Worst-case share of one bus's wire time: per drive per tick an F5, plus a request and a reply when read."""
    return n_per_bus * hz * (FRAME_US["f5"] + ((FRAME_US["req"] + FRAME_US["reply"]) / div if div else 0)) / 1e6


def interleave(ids: list[int], s_lines: list[str]) -> list[int]:
    """Send order that alternates buses (1,4,2,5,3,6 for 1-3 on one bus, 4-6 on the other): a bus then sees a tick every period/(n/buses),
    not a burst of back-to-back ticks that overflows its 3-frame TX FIFO. S line field 5 is the bus's route mask; unknown ids go last."""
    groups: dict[int, list[int]] = {}
    for line in s_lines:
        f = line.split()
        if len(f) >= 9:
            mask = int(f[5])
            groups[int(f[-1][1:])] = [i for i in ids if mask >> i & 1]
    queues = [q for q in groups.values() if q]
    out = [i for k in range(max((len(q) for q in queues), default=0)) for q in queues for i in q[k:k + 1]]
    return out + [i for i in ids if i not in out]


def prepare(rig: Rig, ids: list[int], ma: int, ticket, say: Callable[[str], None] = lambda _: None) -> None:
    """Enable every drive, wait until it stands still, set the (unsaved) current. Raises RuntimeError with the reason."""
    for cid in ids:
        say(f"enabling ID{cid}")
        for _ in range(6):
            if ticket.cancelled.is_set():
                raise InterruptedError
            rig._act(cid, "enable", None, ticket)
            time.sleep(0.4)
            v = rig.servos[cid].rpm()
            if v is not None and abs(v) <= 1:
                break
        else:
            raise RuntimeError(f"ID{cid} will not stand still")
        rig._act(cid, "current", ma, ticket)


def play(rig: Rig, ids: list[int], cfg: dict, hz: float, div: int, lead_ms: float, stagger: float, cancel: Event,
         progress: Callable[[dict], None] = lambda _: None) -> dict:
    """Run the stream for cfg["duration"] s. Returns rows (cid -> [(board_us, counts)]), targets, refs, stats, buses, reason, lost.
    The caller must have prepared the drives; the drives are braked at the end whatever happened."""
    br, n = rig.br, len(ids)
    ids = interleave(ids, br.bus_states(0.2))
    period = round(1e6 / hz)
    total = int(cfg["duration"] * 1e6 / period) + 1
    with rig.lock:
        centers = [rig.deg(rig.servos[c].require_pos() + rig.off[c]) for c in ids]
    refs = [{**cfg, "center": c, "phase": stagger * j * 2 * math.pi / n} for j, c in enumerate(centers)]  # stagger 1: phases spread over one period
    targets = [rig.axis(ref_at((k + j / n) * period / 1e6 + lead_ms / 1e3, refs[j])[0]) - rig.off[ids[j]] for k in range(total) for j in range(n)]  # send order
    lookahead = max(6, min(600, int(0.15e6 / period))) * n
    rows: dict[int, list] = {c: [] for c in ids}
    enabled: dict[int, bool | None] = {c: None for c in ids}
    lost, polled, stats, reason, sent = 0, 0.0, {}, "completed", 0
    t0_board, buses = 0, []
    try:
        with rig.lock:
            br.stream_arm(ids, period, F5_MAX_SPEED, div)
            while sent < min(len(targets), lookahead):
                _, took = br.stream_push(targets[sent:sent + 12])
                sent += took
                if not took:
                    break
            if sent >= len(targets):
                br.stream_end()
            if cancel.is_set():
                raise InterruptedError
            seq = br.frame_seq()
            t0_board = br.stream_go()
        t0 = time.monotonic() + 0.003
        while not cancel.is_set():
            now = time.monotonic()
            if now - t0 >= cfg["duration"] + 0.05:
                break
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
                progress({"elapsed": now - t0, "reads": {c: len(r) for c, r in rows.items()}, "tec_max": stats.get("tec_max"),
                          "underruns": stats.get("underruns")})
                if stats.get("tripped"):
                    reason = "board stopped the stream: host fell behind"
                    break
                if any(v is False for v in enabled.values()):
                    reason = f"a drive reports disabled: {enabled}"
                    break
        else:
            reason = "stopped"
    except InterruptedError:
        reason = "stopped"
    except Exception as exc:
        reason = f"error: {exc}"
    finally:
        with rig.lock:
            for _ in range(3):  # a stats line garbled on an error-passive bus must not leave the drives un-braked
                try:
                    stats = br.stream_stop()
                    break
                except Exception as exc:
                    stop_err = str(exc)
            else:
                reason += f"; stream stop failed: {stop_err}"
            for cid in ids:
                try:
                    rig.brake(rig.servos[cid])
                    rig.synced[cid] = False
                except Exception as exc:
                    reason += f"; brake ID{cid} failed: {exc}"
            try:
                buses = br.bus_states(0.2)
            except Exception:
                pass
    return {"rows": rows, "targets": targets, "refs": refs, "stats": stats, "buses": buses, "reason": reason, "lost": lost, "t0_board": t0_board, "ids": ids}


def per_drive(rig: Rig, cid: int, d: np.ndarray, ref: dict, t0_board: int, cfg: dict) -> dict:
    """Tracking error and read quality of one drive; angles are output-shaft degrees."""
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


def summarize(rig: Rig, ids: list[int], res: dict, cfg: dict, hz: float, div: int, lead_ms: float) -> tuple[dict, dict]:
    """(json row, npz arrays) for one finished play()."""
    st, order = res["stats"], res["ids"]
    row = {"ids": sorted(ids), "order": order, "hz": hz, "div": div, "lead": lead_ms, "status": res["reason"], "lost_lines": res["lost"], "tec": st.get("tec_max"), "rec": st.get("rec_max"),
           "under": st.get("underruns"), "refused": st.get("refused"), "aborts": st.get("aborts"), "buses": res["buses"]}
    save = {"t0_board_us": res["t0_board"], "ids": order, "hz": hz, "div": div, "lead": lead_ms, "targets": np.array(res["targets"])}
    for j, c in enumerate(order):
        d = np.array(res["rows"][c], dtype=np.int64).reshape(-1, 2)
        save[f"t{c}"], save[f"p{c}"] = d[:, 0], d[:, 1]
        row[f"id{c}"] = per_drive(rig, c, d, res["refs"][j], res["t0_board"], cfg)
    return row, save
