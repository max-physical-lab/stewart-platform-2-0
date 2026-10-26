"""The drives' limits per rally hit: Catch's gate (catching/trial.py `limits`, the same function) on each hit's window.

A hit's window runs from the previous hit's wall bounce (the serve's release for the first) to its own: the strike's
prep, cruise and brake, and the way back from the hit before. On it `limits` reads the speed the host's crank angles
ask (the F5 cap RPM_MAX), saturation for SAT_MS, 0x9D's 23° for longer than OVER_MS, a trip; a hit with any of them is a
failure (rally/trial.py: "drive limit"). Besides the gate's verdict, per hit: the largest following error (deg, motor),
the longest saturated run (ms) and where in the strike each broken limit sat (`where`: s from the hit's plate contact,
negative before it: the prep; 0 ± WINDOW/2: the cruise; after it: the brake, then the way back).

Saturation is read per plant step (`drain`: the plant records each step's peak load, balance/stepper.py `load_steps`, and
the log takes them a sample at a time — one numpy read per sample, not one Python call per 0.1 ms step), as Catch's trials
read it (their Log takes every step):
a drive at its ceiling chatters in and out of it within a millisecond, so the rally's 1 ms rows' peak load reads it
saturated throughout (nominal machine, 6 hits: 1 ms peaks 26 of 40 hits past SAT_MS, median 29 ms; per step the
longest run 1.6–13 ms). The following error and its 23° run are the 1 ms rows' (OVER_MS is 100 ms).
"""

from __future__ import annotations

import numpy as np

from catching.oracle import WINDOW
from catching.stroke import FOLLOW_ERR, Log
from catching.trial import limits

SAT = 0.999  # catching/trial.py limits' saturation (load ≥ it)


class DriveLog(Log):
    """catching/stroke.py Log; per row the longest run any drive is in past FOLLOW_ERR (s; 0: none is) and the largest
    |following error| (motor rad); per plant step (`drain`) its time and the drives' peak load, kept from `keep` on."""

    def __init__(self, p):
        super().__init__(p)
        self.run: list[float] = []
        self.errs: list[float] = []
        self.ft: list[float] = []
        self.fl: list[float] = []
        self.f0 = 0  # the step index of ft[0]
        self.ends: list[int] = []  # per row: the step index after it
        self.s = p.s  # the plant steps taken in ft, fl so far end here

    def drain(self) -> None:
        """The plant steps since the last call: their times and peak loads (`ft`, `fl`)."""
        s = self.p.s
        t, load = self.p._stepper.load_steps(self.s, s)  # pyright: ignore[reportOptionalMemberAccess]
        self.ft.extend(t.tolist())
        self.fl.extend(load.tolist())
        self.s = s

    def take(self) -> None:
        a = self.ends[-1] if self.ends else self.f0
        super().take()  # (its load: the steps since the last `drain`, none; the row's is their peak)
        self.load[-1] = max(self.load[-1], max(self.fl[a - self.f0:], default=0.0))
        self.ends.append(self.f0 + len(self.fl))
        s = self._since
        self.run.append(0.0 if np.isnan(s).all() else float(self.p.t - np.nanmin(s)))
        self.errs.append(float(self.now.max()))

    def steps(self, i0: int, i1: int) -> tuple[np.ndarray, np.ndarray]:
        """(t, load) of the plant steps in rows [i0, i1)."""
        a = (self.ends[i0 - 1] if i0 > 0 else 0) - self.f0
        b = self.ends[i1 - 1] - self.f0
        return np.asarray(self.ft[max(a, 0):b]), np.asarray(self.fl[max(a, 0):b])

    def keep(self, i0: int) -> None:
        """Steps before row i0 dropped (a window done: memory stays one window's)."""
        a = (self.ends[i0 - 1] if i0 > 0 else 0) - self.f0
        if a > 0:
            del self.ft[:a], self.fl[:a]
            self.f0 += a


class _Window:
    """`limits`' view of a DriveLog's rows [i0, i1): the steps' loads and times, the rows' 23° run, a trip."""

    def __init__(self, log: DriveLog, i0: int, i1: int):
        self.t, load = log.steps(i0, i1)
        self.load = load.tolist()
        self.over, self.tripped = max(log.run[i0:i1], default=0.0), log.tripped

    def array(self) -> np.ndarray:
        return self.t[:, None]


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end) of each True run."""
    d = np.diff(np.r_[0, mask.astype(np.int8), 0])
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist(), strict=True))


def hit(log: DriveLog, sent: list, p, i0: int, i1: int, t_c: float | None) -> dict:
    """The window of rows [i0, i1) (sent: (host t, crank angles) per tick): `limits`' verdict, follow_err_deg, sat_ms,
    over23_ms and `where` (module doc; t_c None: no contact in it, s from the window's start)."""
    w = _Window(log, i0, i1)
    if w.t.size < 2:
        return {"violated": [], "follow_err_deg": 0.0, "sat_ms": 0.0, "over23_ms": 0.0, "rpm_max": 0.0, "where": {}}
    t, tr = w.t, np.array([r[0] for r in log.rows[i0:i1]])
    ts = [s for s in sent if t[0] <= s[0] < t[-1]]
    m = limits(w, ts, p)  # pyright: ignore[reportArgumentType]  # (a Log's view: load, array(), over, tripped)
    ref = t[0] if t_c is None else t_c
    dt = float(np.median(np.diff(t)))
    longest = max(_runs(np.asarray(w.load) >= SAT), key=lambda r: r[1] - r[0], default=None)
    errs = np.asarray(log.errs[i0:i1])
    where: dict = {}
    if "saturated" in m["violated"] and longest is not None:
        where["saturated"] = [round(float(t[longest[0]] - ref), 4), round(float(t[longest[1] - 1] - ref), 4)]
    if "follow" in m["violated"]:
        past = np.flatnonzero(errs > FOLLOW_ERR)
        where["follow"] = [round(float(tr[past[0]] - ref), 4), round(float(tr[past[-1]] - ref), 4)]
    if "speed" in m["violated"] and len(ts) > 1:
        q, tq = np.array([x for _, x in ts]), np.array([s for s, _ in ts])
        k = int((np.abs(np.diff(q, axis=0)) / np.diff(tq)[:, None]).max(1).argmax())
        where["speed"] = round(float(tq[k + 1] - ref), 4)
    return {**m, "follow_err_deg": float(np.degrees(errs.max())), "over23_ms": 1e3 * w.over,
            "sat_ms": 0.0 if longest is None else 1e3 * dt * (longest[1] - longest[0]), "where": where,
            "err_at": None if not errs.size else round(float(tr[int(errs.argmax())] - ref), 4)}


def phase(t: float) -> str:
    """Where in the strike s from its contact fall (`where`): prep, cruise (the window), after (brake and the way back)."""
    return "prep" if t < -WINDOW / 2 else "cruise" if t <= WINDOW / 2 else "after"


def quantiles(xs) -> dict:
    a = np.asarray(xs, float)
    return {"p50": float(np.median(a)), "p99": float(np.percentile(a, 99)), "max": float(a.max())} if a.size else {}


def summary(rows: list[dict]) -> dict:
    """The drives over every hit of rally/trial.py rows: hits checked, those past a limit (by kind, by kind and phase of
    its start), and per hit the largest following error (deg), the longest saturated run (ms), the speed (rpm)."""
    per = [x["drive"] for r in rows for x in r.get("per_hit", []) if x.get("drive")]
    per += [r["tail_drive"] for r in rows if r.get("limit_hit") is not None and r.get("limit_tail")]
    kinds: dict = {}
    phases: dict = {}
    for d in per:
        for k in d["violated"]:
            kinds[k] = kinds.get(k, 0) + 1
            w = d["where"].get(k)
            if w is not None:
                key = f"{k}:{phase(w[0] if isinstance(w, list) else w)}"
                phases[key] = phases.get(key, 0) + 1
    return {"hits_checked": len(per), "violating_hits": sum(bool(d["violated"]) for d in per), "kinds": kinds,
            "phases": phases, "follow_err_deg": quantiles([d["follow_err_deg"] for d in per]),
            "sat_ms": quantiles([d["sat_ms"] for d in per]), "over23_ms": quantiles([d["over23_ms"] for d in per]),
            "sat_share": float(np.mean([d["sat_ms"] > 0 for d in per])) if per else None,
            "rpm_max": quantiles([d["rpm_max"] for d in per]),
            "err_at": quantiles([d["err_at"] for d in per if d.get("err_at") is not None])}


def rally_bound(failed: int, n: int, conf: float = 0.95) -> float:
    """The one-sided Clopper–Pearson upper bound on P(a rally fails before the cap) from `failed` of `n`."""
    if failed >= n:
        return 1.0
    from scipy.stats import beta

    return float(beta.ppf(conf, failed + 1, n - failed))
