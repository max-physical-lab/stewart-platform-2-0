"""The one delay/error computation of a run: a leg-bench run's (computed at the end of every run; analyses
import this same function) and the shadow's windows (host/shadow/metrics.py: shadow crank vs real reading).
The read position lags the command: read(t) ~ cmd(t - D). D = mean over the six legs of each leg's best-fit shift
(least squares, 0..60 ms, 0.1 ms resolution). Error = read(t) - cmd(t - D) with that one D for all legs: what is left
once the delay is removed. A run slower than `min_peak` (MIN_PEAK) deg/s has no identifiable delay: {"slow": True}.

The rest of a run's statistics live here too: which ticks a statistic counts (`ticks`, the one selector: a caller names it),
the executed path (`command`), the identity of a run's command (`identity`: its label and its root through replays), the drop
accounting (`lossy`), and the gap table and its ledger. Nothing here imports a simulator."""

import datetime
import json
import os
from collections.abc import Callable

import numpy as np

from core import paths
from host.tapes import tape
from host.tapes.tape import REPLAY_DT, TapeFile

# A leg's delay is identified only if it moves at least one encoder count per fine search step (the fit's own grid, FINE_STEP): below
# that the read position is quantization, not the command's delay. The same bound gates the run (its fastest leg).
# (Measured: the still legs' readback σ is 0.001°, the bootstrap CI of the delay is ~0.9 ms at every travel and peak, so neither says more.)
COUNT_DEG = (
    360 / 2**18
)  # deg: one encoder count (18 bits per turn; the roll+ run's readback steps are multiples of it: 0.001373)
FINE_STEP = 1e-4  # s: the fine delay search's grid (its 0.1 ms resolution, stat below)
MIN_PEAK = COUNT_DEG / FINE_STEP  # deg/s: 13.7
MAX_DELAY = 0.060  # s: the search bound. Measured per-leg lag 10.9-14.8 ms (W-B), 11.8-14.6 ms over 66 provenance runs; 60 ms is not
# derived; a best lag that sits on this bound means the bound is too small.
MIN_READS = (
    20  # a leg's delay is fitted from at least this many reads (the run's own floor: fewer ticks than this is no run)
)
MIN_PEAK_LEG = (
    MIN_PEAK  # deg/s (13.7): the same bound per leg. A leg that moves less than one count per fine step cannot show its
)
# delay above the readback's quantisation; its fit is the quantised readback's bias, not an estimate (the roll+ run: legs 2-5 at 1.6-5.1 deg/s
# gave 26-53 ms, legs 0-1 at 61 deg/s gave 12 ms). Derived, not tuned: the run's MIN_PEAK stays as the whole run's gate.


def _require_finite(t: np.ndarray, cmd: np.ndarray) -> None:
    """stat's tick times and commands come from the host's own clock and code: one that is not finite is a fault, and raises ValueError
    naming it (#1382, #1386). A read is not refused: a drive that gives no read is NaN by design (host/rtclient/machine.py to_status), and
    stat masks it per leg (`unread_leg`)."""
    bad = ~np.isfinite(t)
    if bad.any():
        raise ValueError(
            f"{int(bad.sum())} of {len(t)} tick times are not finite (first at tick {int(np.argmax(bad))}): the tick clock gave no "
            "reading while they were written; re-record the run with a readable clock"
        )
    bad = ~np.isfinite(cmd)
    if bad.any():
        k, leg = (int(v) for v in np.argwhere(bad)[0])
        raise ValueError(
            f"{int(bad.sum())} command sample(s) are not finite (first at tick {k}, leg {leg}): the host commanded no number there"
        )


def _errors(t: np.ndarray, cmd: np.ndarray, rd: np.ndarray, D: float, unread: list[int]) -> dict:
    """The error once the one delay D is taken out, over each leg's reads (an unread sample is left out, #1386): rms, rms per leg (None:
    a leg with no read), max, bias."""
    e = np.stack([rd[:, i] - np.interp(t - D, t, cmd[:, i]) for i in range(6)], 1)
    read_n = len(t) - np.asarray(
        unread
    )  # (each leg's reads: its rms over them, the same column sum as a full leg's mean)
    return {
        "rms": float(np.sqrt(np.nanmean(e**2))),
        "rms_leg": [
            None if k == 0 else float(r)
            for k, r in zip(
                read_n, np.sqrt(np.where(np.isnan(e), 0.0, e**2).sum(0) / np.maximum(read_n, 1)), strict=True
            )
        ],
        "max": float(np.nanmax(np.abs(e))),
        "bias": float(np.nanmean(e)),
    }


def stat(t, cmd, read, *, min_peak: float = MIN_PEAK, min_leg: float = MIN_PEAK_LEG) -> dict:
    """t (s, N), cmd and read (deg, N x 6) -> {"slow", "n", "peak", "delay_ms", "delay_leg_ms", "delay_legs", "rms", "rms_leg", "max",
    "bias", "unread_leg"}. The delay is the mean over the legs that move fast enough (`delay_legs`, peak >= min_leg) and have at least
    MIN_READS reads; the other legs' delay_leg_ms is None. No such leg: {"slow": True, "delay_ms": None, "delay_reason"}. The error
    statistics use the one D for all six legs.
    A tick time or command that is not finite raises ValueError: a clock or host fault is no verdict on the run, so no "slow" is made from it
    (#1382). A read that is not finite is a drive that gave none: it is left out of its leg's fit and error statistics and counted
    (`unread_leg`), never read as 0. A leg under MIN_READS reads has no delay (as a slow leg has none); its rms_leg is over the reads it has,
    None only with none (#1386: one NaN read made every candidate delay's error NaN, and argmin then said 0 ms)."""
    t, cmd, rd = np.asarray(t, float), np.asarray(cmd, float), np.asarray(read, float)
    _require_finite(t, cmd)
    rd = np.where(np.isfinite(rd), rd, np.nan)  # (an inf read is no measurement either)
    unread = (~np.isfinite(rd)).sum(0).astype(int).tolist()
    if len(t) < MIN_READS:
        return {"slow": True, "n": int(len(t))}
    peak = float(np.abs(np.gradient(cmd, t, axis=0)).max())
    if peak < min_peak:
        return {"slow": True, "n": int(len(t)), "peak": peak}
    leg_peak = np.abs(np.gradient(cmd, t, axis=0)).max(0)
    legs = [i for i in range(6) if leg_peak[i] >= min_leg and len(t) - unread[i] >= MIN_READS]
    if not legs:
        return {
            "slow": True,
            "n": int(len(t)),
            "peak": peak,
            "delay_ms": None,
            "delay_legs": [],
            "delay_reason": (
                f"no leg moves at least {min_leg:.1f} deg/s (one encoder count per {FINE_STEP * 1e3:.1f} ms)"
                if not (leg_peak >= min_leg).any()
                else f"no leg that moves has {MIN_READS} reads (unread per leg {unread})"
            ),
            "unread_leg": unread,
        }

    def mse(i, tau):
        return float(np.nanmean((rd[:, i] - np.interp(t - tau, t, cmd[:, i])) ** 2))  # (its reads only: #1386)

    best = {}
    for i in legs:
        coarse = np.arange(0.0, MAX_DELAY + 1e-9, 0.001)
        c = coarse[int(np.argmin([mse(i, x) for x in coarse]))]
        fine = np.arange(max(0.0, c - 0.001), min(MAX_DELAY, c + 0.001) + 1e-9, FINE_STEP)
        best[i] = float(fine[int(np.argmin([mse(i, x) for x in fine]))])
    D = float(np.mean([best[i] for i in legs]))
    return {
        "slow": False,
        "n": int(len(t)),
        "peak": peak,
        "delay_ms": 1e3 * D,
        "delay_legs": legs,
        "delay_leg_ms": [1e3 * best[i] if i in best else None for i in range(6)],
        **_errors(t, cmd, rd, D, unread),
        "unread_leg": unread,
    }


WHICH: dict[str, Callable[[dict], bool]] = {
    "commanded": lambda x: x.get("theta_cmd") is not None,  # any tick that carried a command
    "running": lambda x: (
        x.get("phase") == "running" and x.get("theta_cmd") is not None
    ),  # only while the run ran (not paused or ease-out)
}


def ticks(rec: TapeFile, which: str = "commanded") -> list[dict]:
    """The ticks `which` names (WHICH): the one selector, so a caller says which ticks its statistic counts."""
    if which not in WHICH:
        raise ValueError(f"which={which!r}: one of {sorted(WHICH)}")
    return [x for x in rec.ticks if WHICH[which](x)]


def stat_of(rec: TapeFile, which: str = "commanded", *, min_peak: float = MIN_PEAK) -> dict:
    """stat() of a run's ticks (the commanded ones by default: what the engine computes at the end of a run)."""
    T = ticks(rec, which)
    return stat([x["t"] for x in T], [x["theta_cmd"] for x in T], [x["theta_read"] for x in T], min_peak=min_peak)


def command(rec: TapeFile, dt: float = REPLAY_DT) -> np.ndarray:
    """The executed path: theta_cmd (deg, N x 6) of the running ticks over prog, resampled every `dt` of prog, the last sample included."""
    T = ticks(rec, "running")
    if len(T) < 2:
        raise ValueError(f"{rec.path}: no running ticks with a command")
    pr, th = np.array([x["prog"] for x in T]), np.array([x["theta_cmd"] for x in T])
    u = (
        np.arange(round(pr[-1] / dt) + 1) * dt
    )  # (np.interp holds the last value past the end: the final sample is kept)
    return np.stack([np.interp(u, pr, th[:, i]) for i in range(6)], 1)


def recording_hash(rec: TapeFile) -> str:
    """The identity of what the run was told to do: its header's `cmd_sha1` (a traj run), else the hash of its executed path."""
    return rec.header.get("cmd_sha1") or tape.command_hash(command(rec))


def identity(rec: TapeFile) -> dict:
    """{cmd_sha1: the hash of the bytes this run was given; cmd_root: the same through replays (a replay's `replay_of`, else its own)}."""
    sha = recording_hash(rec)
    return {"cmd_sha1": sha, "cmd_root": rec.header.get("replay_of") or sha}


def lossy(rec: TapeFile) -> bool | None:
    """True when the file lost lines (a drop, or a write error); None for a tape/0 file, which does not say; False otherwise."""
    end = rec.end or {}
    if end.get("write_error") or (end.get("dropped") or 0) > 0:
        return True
    return None if end.get("dropped") is None else False


def name(path: str) -> str:
    return os.path.basename(path).removesuffix(".gz").removesuffix(".jsonl")


def _vals(st: dict) -> list[float | None] | None:
    """[peak, delay ms, spread of the per-leg delays, rms, max, bias]; None: a run too slow for a delay."""
    if st.get("slow"):
        return None
    d = [
        x for x in (st.get("delay_leg_ms") or []) if x is not None
    ]  # a shadow window keeps no per-leg delays; a leg left out has none
    return [st["peak"], st["delay_ms"], (max(d) - min(d)) if d else None, st["rms"], st["max"], st["bias"]]


HEAD = (
    f"{'run':34s}{'machine':>12s}{'peak':>6s}{'delay ms':>10s}{'spread':>8s}{'rms deg':>9s}{'max deg':>9s}{'bias':>8s}"
)


def table(runs: list[tuple[str, str, dict]]) -> list[str]:
    """Lines of the table for (name, machine, stat) of each run, then the difference of each other run from the first."""
    out = [HEAD]
    first = _vals(runs[0][2])
    for k, (nm, machine, st) in enumerate(runs):
        v = _vals(st)
        if v is None:
            out.append(f"{nm:34s}{machine:>12s}   (too slow: no delay)")
            continue
        cells = [
            _cell(v[0], 6, 0),
            _cell(v[1], 10, 2),
            _cell(v[2], 8, 2),
            _cell(v[3], 9, 3),
            _cell(v[4], 9, 3),
            _cell(v[5], 8, 3),
        ]
        out.append(f"{nm:34s}{machine:>12s}{''.join(cells)}")
        if k and first is not None:
            d = [None if a is None or b is None else a - b for a, b in zip(v, first, strict=True)]
            dc = [
                _cell(d[0], 6, 0, "+"),
                _cell(d[1], 10, 2, "+"),
                _cell(d[2], 8, 2, "+"),
                _cell(d[3], 9, 3, "+"),
                _cell(d[4], 9, 3, "+"),
                _cell(d[5], 8, 3, "+"),
            ]
            out.append(f"{'  vs ' + runs[0][0][:28]:34s}{'':>12s}{''.join(dc)}")
    return out


def ledger_path() -> str:
    """The gap ledger's file: <state>/legs-ledger.jsonl (core/paths.py)."""
    return str(paths.state_dir() / "legs-ledger.jsonl")


def ledger_row(rec: TapeFile, st: dict) -> dict:
    """One ledger row of a run: its date, name, machine, firmware, command identity, drop accounting and stat."""
    wall = rec.header.get("wall")
    date = datetime.datetime.fromtimestamp(wall, datetime.UTC).isoformat(timespec="seconds") if wall else None
    ident = identity(rec)
    return {
        "date": date,
        "run": name(rec.path),
        "machine": rec.header.get("machine"),
        "fw": rec.header.get("fw"),
        "cmd_sha1": ident["cmd_sha1"],
        "cmd_root": ident["cmd_root"],
        "lossy": lossy(rec),
        "stat": st,
    }


def append_ledger(path: str, rows: list[dict]) -> list[dict]:
    """Append the rows whose run is not in the ledger yet; returns those appended."""
    seen = set()
    if os.path.exists(path):
        with open(path) as f:
            seen = {json.loads(ln)["run"] for ln in f if ln.strip()}
    new = [r for r in rows if r["run"] not in seen]
    if new:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a") as f:
            for r in new:
                f.write(json.dumps(r) + "\n")
    return new


def _cell(x: float | None, width: int, prec: int, sign: str = "") -> str:
    """One column: a number in `width` characters with `prec` decimals (`sign` "+" for a difference), `-` for a missing one."""
    return f"{'-':>{width}}" if x is None else f"{x:{sign}{width}.{prec}f}"
