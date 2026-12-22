"""The vision calibration's Live as a stream (replaces the back-to-back stills of host/camera/visioncal.py): every detection camd makes is paired
with the crank angles at ITS exposure, judged, and kept as one row carrying its own uncertainty.

Computes what the judge does not: every detection as a timed row (crank at its τ-shifted exposure, σ from crank speed), streamed.

    t_exp   = t_recv − τ           τ: the store's camera latency (tau_s, tau_sd_s; ident/camlatency.py lamp); until one is measured the nominal latency (the row's tau_known)
    q, v    = ReadHistory.at(t_exp) the G474's stamped reads around the exposure (host/link/readhist.py); NaN: no trusted pair → not ok
    e       = judge(q, ids, px)     host/camera/visionwork.py in its child: e = true − q (deg), rms_px (the board model's reprojection)
    σ_row   = |v|max · sqrt(τ_sd² + (E/2)²)   the crank's speed times the time's uncertainty; E: the exposure (its bound: 1/fps);
                                       τ not measured: τ_sd is the estimator's range (visiondelay HI, a bound): a row at rest is trusted
    trusted = rms_px ≤ TRUST_PX and σ_row ≤ ROW_SIGMA_DEG

ROW_SIGMA_DEG (0.15°: the camera's own still noise, host/cal/camnoise.py) is the speed limit of a streamed row: at 30 °/s it holds with
δt ≤ 5 ms. The judge runs in its child, one call after another, so rows come out in detection order; each is emitted through `on_row`.
Camera frames come from camd over HTTP (host/camera/camdfeed.py); crank angles from the machine's stamped reads (host/link/readhist.py ReadFeed,
polled faster than the reads come). camd detects at its full rate only while its owner says it needs it (`full`); else the stream takes the
idle rate, one a second (#491).
"""

from __future__ import annotations

import math
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future

import numpy as np

from host.base.stopthread import join as join_thread
from host.base.worker import Worker
from host.cal.stills import MIN_IDS
from host.cal.visionlimits import TRUST_PX
from host.camera import camdfeed
from host.camera import visiondelay as VD
from host.link.readhist import ReadFeed, ReadHistory

ROW_SIGMA_DEG = 0.15  # deg: a streamed row's uncertainty limit (the camera's still noise; see the module doc)
POLL_WAIT = 0.02  # s: a camd call waits this long for the next detection (the crank is read between calls)
IDLE_WAIT = 0.5  # s: the same while the full rate is not asked (camd detects once a second then): the longest a new need of it waits
RETRY_S = 0.5  # s: after camd does not answer, the wait before the next try
PENDING = 64  # judge calls waiting at most (a slow judge: the oldest waiting detection is dropped, counted)


class VisionStream:
    def __init__(
        self,
        *,
        reads: ReadFeed,
        store_path: str,
        on_row: Callable[[dict], None],
        tau_s: float = 0.0,
        tau_sd_s: float = math.nan,
        exposure_s: float = 1 / 30,
        fetch: Callable[..., dict] | None = None,
        full: Callable[[], bool] = lambda: True,
        worker: Worker,
        geom: Callable[[], dict | None] = lambda: None,
        on_pose: Callable[[np.ndarray, float], None] | None = None,
        on_session_pose: Callable[[np.ndarray, float, object], None] | None = None,
        on_gap: Callable[[], None] = lambda: None,
    ):
        """reads: the machine's stamped reads (host/link/readhist.py ReadFeed, started with the stream); on_row(row): each row, in detection
        order. tau_s, tau_sd_s: the camera's offset (none measured: unknown, every row says so); exposure_s: the exposure's bound (s).
        on_pose(pose, t_mono): the plate's pose a judged still gives (the judge's `plate`), at its exposure's monotonic instant.
        full(): whether camd's full rate is needed now, asked before each call; False: the call is `fetch(since, IDLE_WAIT, False)`."""
        self.reads, self.store_path, self.on_row = reads, store_path, on_row
        self.on_pose = on_pose  # (pose mm/deg, the exposure's monotonic time) of each still whose pixels fit (rms_px ≤ TRUST_PX): the host's camera pose
        self.on_session_pose = on_session_pose
        self.on_gap = on_gap
        self.geom = geom  # the identification the session's host drives (host/camera/visionwork.py applied_geom), read at each row
        self.tau, self.tau_sd, self.exposure = float(tau_s), float(tau_sd_s), float(exposure_s)
        self.fetch = (
            fetch or camdfeed.detections
        )  # (camd's client: looked up at the call, so a test may stand in for it)
        self.full = full
        self.error: str | None = None  # what stopped the last step (camd): the thread lives on
        self.tap: Callable[[dict], None] | None = (
            None  # a recording's (host/served/realrecord.py ServedRecording): each detection as the camera saw it, in detection
        )
        # order, once it is judged: {seq, mono, t_exp (monotonic s), ids, px (raw, as camd gave them), pose (the judged plate pose, mm and deg; None: not
        # placed or a poor fit), rms_px}. The one place the hub reads camd's detections: a recording takes them here, never from a reader of its own (#423)
        self.counts = {
            "detections": 0,
            "rows": 0,
            "gap": 0,
            "few": 0,
            "no_reads": 0,
            "dropped": 0,
            "errors": 0,
            "restarts": 0,
        }
        self.sighting: dict | None = (
            None  # {mono, corners}: the latest detection's (None until the camera has made one)
        )
        self._worker = worker  # the judge child: its owner (VisionCal, or the session through realbuild) closes it, never this stream
        self._pending: deque[tuple[dict, Future | None]] = (
            deque()
        )  # (meta, the judge's future; None: already known not judged)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="vision-stream", daemon=True)

    @property
    def hist(self) -> ReadHistory:
        return self.reads.hist

    def start(self) -> None:
        self.reads.start()
        if (
            self._thread.ident is not None and not self._thread.is_alive()
        ):  # ended: a thread starts once, so a new one takes its place (round 7 P7)
            self._thread = threading.Thread(target=self._run, name="vision-stream", daemon=True)
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> bool:
        """True when the thread has ended (and its reads are stopped); False: it still runs and reads and judges, so the reads stay open."""
        self._stop.set()
        if not join_thread(self._thread, "vision stream"):
            return False
        self.reads.stop()
        return True

    @property
    def thread(self) -> threading.Thread:
        """The stream's current thread (a dead one is replaced by `start`)."""
        return self._thread

    def ended(self) -> bool:
        return not self._thread.is_alive()

    # ---- the thread ----
    def _run(self) -> None:
        since: int | None = None
        while not self._stop.is_set():
            try:
                if since is None:
                    since = int(self.fetch(None, 0.0)["head"])  # from now on: nothing before the stream started
                got = self.fetch(since, POLL_WAIT) if self.full() else self.fetch(since, IDLE_WAIT, False)
                self.error = None
            except Exception as e:  # noqa: BLE001 camd down, the machine's link: said in `error`; the stream carries on when they answer
                self.on_gap()
                self.error = f"{type(e).__name__}: {e}"
                self._stop.wait(RETRY_S)
                since = self._resync(since)
                continue
            try:
                if got.get("gap", 0):
                    self.on_gap()
                self.counts["gap"] += int(got.get("gap", 0))
                for d in got["dets"]:
                    self.counts["detections"] += 1
                    since = d["seq"]
                    self.submit(d)
                self.collect()
            except Exception as e:  # noqa: BLE001 a row's failure (a voided increment, a judge's, a log's) is counted and said; the thread lives on (round 7 P7)
                self.on_gap()
                self.counts["errors"] += 1
                self.error = f"{type(e).__name__}: {e}"
                self._stop.wait(RETRY_S)

    def _resync(self, since: int | None) -> int | None:
        """After a failed call: camd's head now. Behind `since`, camd restarted (its numbers start again; asked past its head, it refuses
        every call: 12-05, the stream stood 25 min after a REAL deploy restarted camd): from its head on, counted in `restarts`. camd still
        down, or no `since` yet: kept (the next try asks again)."""
        if since is None:
            return None
        try:
            head = int(self.fetch(None, 0.0)["head"])
        except Exception:  # noqa: BLE001 camd still down: the loop's next call says so
            return since
        if head >= since:
            return since
        self.on_gap()
        self.counts["restarts"] += 1
        return head

    def submit(self, d: dict) -> None:
        self.sighting = {
            "mono": d["mono"],
            "corners": len(d["ids"]),
        }  # the latest detection, judged or not: what `cal status` reads as board in view
        t_exp = d["mono"] - self.tau
        q, v, source = self.reads.at_with_source([t_exp])
        meta = {
            "seq": d["seq"],
            "mono": d["mono"],
            "t_exp": t_exp,
            "at": d["wall"],
            "corners": len(d["ids"]),
            "q": q[0],
            "v": v[0],
            "ids": d["ids"],
            "px": d["px"],
            "sids": d.get("sids") or [],  # the stickers' corners (camd's, #1030): an older camd sends none
            "spx": d.get("spx") or [],
            "_source": source,
        }
        if len(self._pending) >= PENDING:
            self.on_gap()
            self._pending.popleft()
            self.counts["dropped"] += 1
        if (
            len(d["ids"]) < MIN_IDS and len(meta["sids"]) < MIN_IDS
        ):  # (a still's minimum, host/cal/stills.py: fewer do not fix the plate's pose)
            self.counts["few"] += 1
            why = f"{len(d['ids'])} board corners, {len(meta['sids'])} sticker corners seen: ≥ {MIN_IDS} of one are needed (lit, in view?)"
            self._pending.append(({**meta, "why": why}, None))
            return
        if not np.isfinite(q).all():
            self.counts["no_reads"] += 1
            meta = {**meta, "why": f"no trusted encoder reads around the exposure ({self.reads.why(t_exp)})"}
            if self.on_pose is None and self.on_session_pose is None:
                self._pending.append((meta, None))
                return
            # the plate's pose is from pixels only, so it is still judged: the whole-turn recovery needs it exactly when a leg has no read
        still = {
            "q": q[0].tolist(),
            "ids": d["ids"],
            "px": d["px"],
            "sids": meta["sids"],
            "spx": meta["spx"],
            "mono": d["mono"],
        }
        fut = self._worker.call("judge", still, self.geom())
        self._pending.append((meta, fut))

    def collect(self) -> None:
        while self._pending and (self._pending[0][1] is None or self._pending[0][1].done()):
            meta, fut = self._pending.popleft()
            if not self.reads.source_current(meta["_source"]):
                continue
            judged, why = (
                None,
                meta.get("why"),
            )  # why: already known not judged (its crank is not read); the pose may still be judged
            if fut is not None:
                try:
                    judged = fut.result()
                except Exception as e:  # noqa: BLE001 the judge failed (the model, the FK): the row says so
                    failed = f"the judge failed: {type(e).__name__}: {e}"
                    why = (
                        failed if why is None else f"{why}; {failed}"
                    )  # (a still with no read is judged for its pose: a failure there is said beside it, not under it)
            if judged is None or why is not None:
                if judged is not None:
                    self._hand_pose(meta, judged)
                self._emit(self._not_judged(meta, str(why)), meta["_source"])
            else:
                self._emit(self._row(meta, judged), meta["_source"])
            self._seen(meta, judged)

    def _hand_pose(self, meta: dict, j: dict) -> None:
        """A judged still's plate pose (pixels only: no read enters it) to `on_pose`, at its exposure's monotonic instant (arrival − τ)."""
        if j.get("plate") is not None and float(j["rms_px"]) <= TRUST_PX:
            pose = np.asarray(j["plate"], float)
            if self.on_session_pose is not None:
                self.on_session_pose(pose, meta["t_exp"], meta["_source"])
            elif self.on_pose is not None:
                self.on_pose(pose, meta["t_exp"])

    def _seen(self, meta: dict, judged: dict | None) -> None:
        """The detection to the recording's tap (`tap`), after its row went out. A tap that raises is counted in `errors` and said in `error`: it never takes a row or the thread."""
        tap = self.tap
        if tap is None:
            return
        fit = None if judged is None else float(judged["rms_px"])
        plate = (
            None if judged is None or judged.get("plate") is None or fit is None or fit > TRUST_PX else judged["plate"]
        )
        try:
            tap(
                {
                    "seq": meta["seq"],
                    "mono": meta["mono"],
                    "t_exp": meta["t_exp"],
                    "ids": meta["ids"],
                    "px": meta["px"],
                    "pose": plate,
                    "rms_px": fit,
                }
            )
        except Exception as e:  # noqa: BLE001 a recording's fault, not the camera's: counted
            self.counts["errors"] += 1
            self.error = f"tap: {type(e).__name__}: {e}"

    def _not_judged(self, meta: dict, why: str) -> dict:
        return {
            "at": meta["at"],
            "mono": meta["mono"],
            "t_exp": meta["t_exp"],
            "seq": meta["seq"],
            "ok": False,
            "why": why,
            "tau_s": self.tau,
            "tau_sd_s": None if math.isnan(self.tau_sd) else self.tau_sd,
            "trusted": False,
            "e_deg": None,
            "read_deg": None,
            "rms_deg": None,
            "rms_px": None,
            "corners": meta["corners"],
        }

    def _row(self, meta: dict, j: dict) -> dict:
        v_max = float(np.max(np.abs(meta["v"])))  # rad/s, the fastest leg at the exposure
        # the time's uncertainty: τ's σ once measured; until then the offset used (0) is off by at most the estimator's range (VD.HI):
        # a bound, not a σ, so a row at rest is trusted either way and a moving one only as slow as that bound allows
        t_sd = self.tau_sd if math.isfinite(self.tau_sd) else VD.HI
        sigma = math.degrees(v_max * math.sqrt(t_sd**2 + (self.exposure / 2) ** 2))
        e = [round(float(x), 4) for x in j["e_deg"]]
        rms_px = float(j["rms_px"])
        self._hand_pose(meta, j)
        return {
            "at": meta["at"],
            "mono": meta["mono"],
            "t_exp": meta["t_exp"],
            "seq": meta["seq"],
            "ok": True,
            "why": None,
            "e_deg": e,
            "read_deg": [round(math.degrees(x), 4) for x in meta["q"]],
            "plate": j.get("plate"),
            "rms_deg": round(float(np.sqrt(np.mean(np.square(e)))), 4),
            "rms_px": round(rms_px, 3),
            "corners": int(j["corners"]),
            "sticker_corners": int(j.get("sticker_corners", 0)),
            "speed_deg_s": round(math.degrees(v_max), 3),
            "sigma_deg": round(sigma, 4),
            "tau_known": math.isfinite(self.tau_sd),
            "tau_s": self.tau,
            "tau_sd_s": None if math.isnan(self.tau_sd) else self.tau_sd,
            "trusted": bool(rms_px <= TRUST_PX and sigma <= ROW_SIGMA_DEG),
        }

    def _emit(self, row: dict, source=None) -> None:
        self.counts["rows"] += 1
        if source is not None:
            row["_source"] = source
        self.on_row(row)
