"""What each stream's samples cost to arrive: latency = arrival − the host's time at the sample's device stamp (registry.Clocks).

One LatencyMeter a host. Every sample comes in through `heard` (stream, device, its device time, the host's arrival), which also feeds the
device's ClockModel, so the map and the table see the same samples in the same order; `ping` feeds a device's downlink. Both take the
meter's lock: the G474's STATUS comes on the tick thread, the ESP's lines on the link's reader, a ping's answer on a request's thread.
Each stream keeps its last KEEP latencies and the device's θ at each (`table`: p50/p99/max, lost, the clock's drift over the window).

What a latency means depends on the device's map: with a downlink offset (the G474's own in each STATUS; the ESP's from pings) it is
absolute, up to half the two least latencies' difference (model.py: NTP's assumption); without one θ = −(the least uplink latency) and
the latency is above that floor (`floor: true` in the table: the least is 0 by construction). The offline table (a raw link log
replayed offline) uses this same class.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from itertools import pairwise

from .model import ClockModel
from .registry import Clocks

KEEP = 4096  # samples a stream keeps (4 s of a 1 kHz stream)


def pct(xs: list[float], p: float) -> float:
    """Nearest-rank percentile of a non-empty sorted list."""
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]


def summary(xs: list[float], res: float | None = None) -> dict:
    """n, p50/p99/max in ms (2 decimals) of samples in s; `res`: the samples' resolution (s), reported as res_ms."""
    out: dict = {"n": len(xs), "p50_ms": None, "p99_ms": None, "max_ms": None}
    if xs:
        xs = sorted(xs)
        out |= {
            "p50_ms": round(pct(xs, 50) * 1e3, 2),
            "p99_ms": round(pct(xs, 99) * 1e3, 2),
            "max_ms": round(xs[-1] * 1e3, 2),
        }
    if res is not None:
        out["res_ms"] = round(res * 1e3, 2)
    return out


class _Stream:
    def __init__(self, dev: str, keep: int):
        self.dev = dev
        self.rows: deque[tuple[float, float, float]] = deque(maxlen=keep)  # (arrival, latency, θ) host s, s, s
        self.lost = 0


class LatencyMeter:
    def __init__(self, clocks: Clocks, keep: int = KEEP):
        self.clocks, self.keep = clocks, keep
        self._streams: dict[str, _Stream] = {}
        self._lock = threading.Lock()

    def heard(
        self, stream: str, dev: str, sample: float, received: float, off: float | None = None, lost: int = 0
    ) -> float:
        """A sample of `stream` stamped `sample` (device `dev`'s s) in at host time `received`; `off`: the device's downlink offset riding
        it (the G474's STATUS); `lost`: samples of the stream known missing before it (a seq's jump). The latency (s), NaN: no stamp."""
        with self._lock:
            m = self.clocks[dev]
            m.sample(received, sample, off)
            s = self._stream(stream, dev)
            s.lost += lost
            if math.isnan(sample):
                return math.nan
            lat = received - m.host(sample)
            s.rows.append((received, lat, m.theta))
            return lat

    def ping(self, dev: str, sent: float, sample: float, back: float) -> None:
        """A ping to `dev` written at `sent`, answered with its time `sample`, the answer in at `back` (model.ClockModel.ping)."""
        with self._lock:
            self.clocks[dev].ping(sent, sample, back)

    def model(self, dev: str) -> ClockModel:
        return self.clocks[dev]

    def local(self, dev: str, t: float) -> float:
        """`dev`'s time at host time `t` by its map; NaN before it has one."""
        with self._lock:
            m = self.clocks[dev]
            return math.nan if math.isnan(m.up) else m.local(t)

    def reset(self, dev: str, rebase: float | None = None) -> None:
        """`dev` restarted (its clock from 0): its map begins again (registry.Clocks.reset: `rebase`, its own from now on); its streams'
        rows stay (θ's jump keeps the drift out of the window)."""
        with self._lock:
            self.clocks.reset(dev, rebase)

    def _stream(self, name: str, dev: str) -> _Stream:
        s = self._streams.get(name)
        if s is None:
            s = self._streams[name] = _Stream(dev, self.keep)
        return s

    def table(self) -> dict:
        """Per stream: its device, the latency summary (ms) over its window, lost, the window (s), the device clock's drift over it (ppm:
        dθ/dt, θ's least-squares slope; None under 1 s) and whether the latency is above the floor (no downlink offset: model.py)."""
        with self._lock:
            out = {}
            for name, s in self._streams.items():
                rows = list(s.rows)
                m = self.clocks[s.dev]
                span = rows[-1][0] - rows[0][0] if rows else 0.0
                out[name] = summary([r[1] for r in rows]) | {
                    "dev": s.dev,
                    "lost": s.lost,
                    "span_s": round(span, 3),
                    "drift_ppm": _drift(rows) if span >= 1.0 else None,
                    "floor": math.isnan(m.off),
                    "theta_s": round(m.theta, 6),
                }
            return out


def _drift(rows: list[tuple[float, float, float]]) -> float | None:
    """θ's least-squares slope over the rows (ppm); None if θ jumped (a restart: more than 10 ms between two rows)."""
    t = [r[0] for r in rows]
    th = [r[2] for r in rows]
    if any(abs(b - a) > 0.01 for a, b in pairwise(th)):
        return None
    n = len(t)
    mt, mth = sum(t) / n, sum(th) / n
    den = sum((x - mt) ** 2 for x in t)
    return round(sum((x - mt) * (y - mth) for x, y in zip(t, th, strict=True)) / den * 1e6, 2) if den > 0 else None
