"""Host side of the G474 bridge's board-timed F5 stream (firmware/g474/bridge/stream.c): commands and stats parsing."""
import threading
import time


class StreamMixin:
    """Needs the Bridge's _cond, error, raw() and the stream_rx dict (replies are stored by Bridge._handle)."""

    _cond: threading.Condition
    error: str | None
    stream_rx: dict[str, list[str]]

    def raw(self, line: str) -> None:
        raise NotImplementedError

    # ---------- board-timed F5 stream (G474 bridge, firmware/g474/bridge/stream.c) ----------
    def _stream_cmd(self, line: str, tag: str, timeout: float = 0.5) -> list[str]:
        with self._cond:
            self.stream_rx.pop(tag, None)
        self.raw(line)
        end = time.monotonic() + timeout
        with self._cond:
            while tag not in self.stream_rx and time.monotonic() < end:
                if self.error:
                    raise ConnectionError(self.error)
                self._cond.wait(0.005)
            if tag not in self.stream_rx:
                raise ConnectionError(f"stream: no {tag} reply to {line.split()[0]}")
            return self.stream_rx[tag]

    def stream_arm(self, cids: int | list[int], period_us: int, speed: int, read_div: int = 0):
        """One drive, or up to 3 sharing the bus (period_us is each drive's period; push targets in send order: drive 0, 1, 2, 0, ...).
        read_div m > 0: the board asks each drive for 0x31 right after its F5, every m-th tick (replies arrive as F lines)."""
        ids = ",".join(f"{c:x}" for c in ([cids] if isinstance(cids, int) else cids))
        self._stream_cmd(f"a {ids} {period_us} {speed} {read_div}", "AS")

    def stream_push(self, axes: list[int]) -> tuple[int, int]:
        """Append absolute axis targets (<= 12 per line); returns (ring slots still free, accepted)."""
        r = self._stream_cmd("b " + " ".join(map(str, axes)), "B")
        return int(r[0]), int(r[1])

    def stream_end(self):
        """Every target is in: the board stands down when its ring empties (not an underrun)."""
        self._stream_cmd("b e", "B")

    def stream_go(self) -> int:
        return int(self._stream_cmd("w", "W")[0])

    def stream_stop(self) -> dict:
        self._stream_cmd("z", "Z")
        return self.stream_stats()

    def stream_stats(self) -> dict:
        for _ in range(2):  # a report line the bridge had no room to send is asked for again
            try:
                return self._stream_stats()
            except ConnectionError:
                if self.error:
                    raise
        return self._stream_stats()

    def _stream_stats(self) -> dict:
        """Board-side enqueue lateness against the ideal tick grid (us, TIM2) and the ring state."""
        with self._cond:
            for t in list(self.stream_rx):
                if t in ("Y", "Y2", "YH", "YE") or t.startswith("YW"):
                    del self.stream_rx[t]
        self.raw("y")
        end = time.monotonic() + 0.5
        with self._cond:
            while "YH" not in self.stream_rx and time.monotonic() < end:
                self._cond.wait(0.005)
            try:
                rx = {t: [int(x) for x in v] for t, v in self.stream_rx.items() if t in ("Y", "Y2", "YH", "YE") or t.startswith("YW")}
            except ValueError:  # a report line garbled on the way (seen when a bus is error-passive): ask again, like a missing one
                raise ConnectionError("stream: garbled stats line") from None
        if not {"Y", "Y2", "YH"} <= set(rx):
            raise ConnectionError("stream: no stats reply")
        y, y2, hist = rx["Y"], rx["Y2"], rx["YH"]
        n = y[3]
        s1, s2 = (y2[0] << 32) | y2[1], (y2[2] << 32) | y2[3]
        lat_mean = s1 / n if n else 0.0
        var = max(0.0, s2 / n - lat_mean * lat_mean) if n else 0.0
        wire = {}
        for t, w in rx.items():
            if t.startswith("YW") and w[0] > 1:  # SOF timestamps tick once per CAN bit time (2 us at 500 kbit/s)
                wn, ws, ws2 = w[0], (w[1] << 32) | w[2], (w[3] << 32) | w[4]
                mean = ws / wn
                wire[t[2:]] = {"n": wn, "mean_us": mean * 2, "std_us": max(0.0, ws2 / wn - mean * mean) ** 0.5 * 2,
                               "min_us": w[5] * 2, "max_us": w[6] * 2}
        return {"wire": wire, "running": bool(y[0]), "tripped": bool(y[1]), "finished": bool(y[2]), "n": n, "underruns": y[4], "lat_min_us": y[5],
                "lat_max_us": y[6], "entry_max_us": y[7], "interval_dev_max_us": y[8], "lat_mean_us": lat_mean,
                "lat_std_us": var ** 0.5, "interval_dev_rms_us": (y2[4] / (n - 1)) ** 0.5 if n > 1 else 0.0,
                "tec_max": rx.get("YE", [0, 0, 0])[0], "rec_max": rx.get("YE", [0, 0, 0])[1], "tec_rises": rx.get("YE", [0, 0, 0])[2], "ring_fill": y2[5], "refused": y2[6], "aborts": y2[7], "hist_us": hist}
