"""A run of the served machine, recorded: the tape (sp2.tape/1) and the replay page's hwc.run/1 document (web/replay.html).

`{type: record, script, name, …}` (host/served/realscripts.py) runs a script and taps the host while it does: host/tapes/runlog.py's Recorder, the
host's own per-tick record, the same on the real, the emulated and the simulated machine. When the script is over (or a Stop, the page
leaving, … ended it: `meta.ended`) the tap is removed under the tick's lock, and the files are made in a child process of their own (`RunFiles.make`, host/served/runfiles.py: its
export's peak and its writes are no work for the hub's heap or GIL; the hub sends the run's arrays, as buffers, and waits for the answer).

The tape (runbundle.tape_file, host/tapes/tapeout.py write_run) is the record. The document (`<runs>/<name>.json`) is exported
from that tape by host/served/tape_export.py, the one builder of hwc.run/1 documents, so a recording and its export are one code path."""

from __future__ import annotations

import contextlib
import inspect
import logging
import math
import os
import threading
import time
from collections.abc import Collection, Mapping, Sequence
from typing import Any
from pathlib import Path
from uuid import uuid4

import numpy as np

from core import paths
from host.emu import geomread
from host.machine.espaux import is_beat
from host.served import recimu, recvideo, runbundle
from host.served.autorecord import Motion
from host.sense.marker import N_IDS, pad
from host.tapes import tape
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run
from host.tapes.runlog import Recorder, RunLog, SentLog
from host.tapes.jsonsafe import json_safe

# The export loads MuJoCo through host/served/tape_export.py (its IK and its frame solver): it is imported where it runs (make), so the real
# machine's process imports this module without the simulator.

_LOG = logging.getLogger(__name__)

TICK_BYTES = 1100  # a bound on the bytes the tap holds per host tick (the limits derive from it: routinerun.MAX_S). Measured 266 B since the columnar Recorder (#486; tests/test_session_rec.py); the bound is kept so no recording's length limit moves with the fix
EVENT_BYTES = 700  # bytes one logged event holds (measured, the same test)
TAP_BUDGET = 150e6  # bytes a recording may hold until its files are made


def tap_limit_s(budget: float, hz: float, per_tick: float) -> float:
    """The longest recording (s) `budget` bytes hold at `hz` ticks a second of `per_tick` bytes each: the derivation a routine's length limit takes (the session's MAX_S is held under the same budget by tests/test_session_rec.py)."""
    return budget / (hz * per_tick)


ARRIVALS_MAX = 20_000  # stream targets one recording keeps: a session recording's MAX_S (120 s) at the page's fastest sender, a 120 Hz display's frame (14,400)
EVENTS_MAX = 50_000  # lines of the event log one recording keeps (a runaway logger cannot fill the memory; the count past it is kept: events_dropped)
AUX_MAX = 30_000  # the ESP's AUX lines one recording keeps (#423: the plate IMU at 200 Hz over the longest recording, 130 s, is 26,000; past it: aux_dropped)
AUX_BYTES = 240  # bytes one kept `imu` line holds, a (t, seq, text) tuple and its list slot (its longest text, 60 chars: 223 B; firmware/esp32c3-link/src/imu.cpp; tests/test_record_aux.py); AUX_MAX: 7.2 MB. Another line may run to the AUX text's 224 chars (~390 B) but is rare (a range answer, a boot)
# is held on top of TAP_BUDGET (the ticks' and the log's), so no recording's length limit moves for it
CAM_MAX = 4_000  # camd's detections one recording keeps (#423): the longest recording, 130 s, at camd's MAX_FPS (15, vision/camd.py: the rate it detects at while watched) is
# 1,950; twice that. Past it: camera_dropped. Held on top of TAP_BUDGET, as AUX_MAX is
CAM_BYTES = 5_200  # bytes one kept detection holds: its (N_IDS, 2) pixel rows (4.6 kB, host/sense/marker.py pad), the pose and the tuple (measured 5,040, tests/test_camtape.py); CAM_MAX: 21 MB
TEE_SKIP = frozenset(
    {"ticks"}
)  # the jitter summary a session's close logs, not an event (the tape's tick times are the ticks' own: their spacing is the jitter)
RESERVED = {"index"}  # the run list's own file (index JSON)
TAPE_OWNED = (
    *tape.PROVENANCE_KEYS,
    "rate",
    "ended",
    "loop",
)  # written at the header's top level or the end line, not in `meta`


def camera_of(live):
    """The hub's vision stream (host/camera/visionstream.py): where camd's detections reach the hub, and what a recording taps for its camera frames
    (`ServedRecording.attach(camera=)`). None: the hub has no vision calibration."""
    vc = live.vision
    return None if vc is None else vc.stream


def capture_homing(live, s, epoch: int, seconds: float):
    """Capture the landed plate through the shared daemon and camera taps."""
    rec = ServedRecording(
        f"homing-{uuid4().hex}", "homing", {"kind": "session", "machine": str(live.spec), "homing_capture": True}
    )
    with live.swap, s.runner.lock:
        live.stops.check(epoch)
        if live.session is not s or live.absent:
            raise ValueError("homing: session changed")
        if live.recs.session_rec is not None or live.recs.recording is not None:
            raise ValueError("homing: another recording holds the tap")
        if s.status().state != "off":
            raise ValueError("homing: drives must remain off")
        if s.host.enable_until is not None and s.host.enable_until > s.clock.now():
            raise ValueError("homing: an Enable is still settling")
        rec.attach(s.host, s.machine, s.runner, camera=camera_of(live), ball=s.ball)
        live.recs.session_rec = rec
    try:
        s.clock.sleep(seconds)
    finally:
        with s.runner.lock:
            owned = live.recs.session_rec is rec
            if owned:
                live.recs.session_rec = None
                rec.detach()
    if not owned:
        raise ValueError("homing: recording ended before capture completed")
    with live.swap, s.runner.lock:
        live.stops.check(epoch)
        if live.session is not s or live.absent or s.status().state != "off":
            raise ValueError("homing: session changed or drives are no longer off")
    if rec.ticks() == 0:
        raise ValueError("homing: no encoder samples recorded")
    return rec.run()


def doc_path(name: str) -> Path:
    return runbundle.doc_file(name)


def stamp_name(machine: str, script: str) -> str:
    return f"real-{machine.replace(':', '-').replace('/', '-')}-{script}-{time.strftime('%m%d-%H%M%S')}"


def _fault_meta(machine) -> dict:
    """The firmware fault standing when the recording attaches, if any (#1237: a fault entered
    before the recording started -- an emulated move home faulting first -- is otherwise lost:
    the tap sees no fault event and no meta carried it)."""
    msg = machine.msg
    fault = None if msg is None else msg.status.fault
    return {"fault": fault} if fault else {}


def _legs_meta(host) -> dict:
    """The mechanism section the host's IK was built from, as the recording's `legs_geom` (the export's FK, #931); {} for CAD's legs."""
    geom = host.legs_geom
    return {} if geom is None else {"legs_geom": {geomread.MECH: geom[geomread.MECH]}}


def _refuse_held(tap, what: str) -> None:
    """One recording at a time holds a stream's tap: a second is refused it (the session's gates come first), but for the one that takes it over
    from a recording that gives way (`ServedRecording.detach`)."""
    holder = tap.__self__ if inspect.ismethod(tap) else None
    if tap is not None and not (isinstance(holder, ServedRecording) and holder.gives_way):
        raise RuntimeError(f"another recording holds {what}")


class ServedRecording:
    """The tap on the served machine's host while a script, a trial or a session recording runs (attach and detach under the tick's lock: host/served/rtrun.py)."""

    def __init__(
        self, name: str, label: str, meta: dict, video_s: float | None = None, taken: Collection[str] = frozenset()
    ):
        """`taken`: the names under way (RecordingState.names), read by the caller before the files are looked for here: a recording leaves the
        one for the other as it is written."""
        if not paths.RECORD_NAME.match(name) or name in RESERVED:
            raise ValueError(
                f"record name {name!r}: letters, digits, _ - . (a file name), at most 64, not {sorted(RESERVED)}"
            )
        if name in taken:
            raise ValueError(
                f"record name {name!r}: a recording of that name is being taken or written: choose another"
            )
        if runbundle.tape_file(name).exists() or doc_path(name).exists():
            raise ValueError(f"record name {name!r}: a recording of that name is there: choose another")
        self.name = name
        self.label = label
        self.meta = meta
        self.trim = None
        self.t0 = 0.0  # host s the tap began (the frame's elapsed time)
        self.tap, self._host = Recorder(), None
        self.sent = (
            SentLog()
        )  # (link s, crank angles sent) per tick, while the run is on (host/served/rtrun.py sent_log)
        self.events: list[
            dict
        ] = []  # the session's event-log lines while tapped (attach(log=)): what the machine was asked and said, in link s
        self.events_dropped = 0  # lines past EVENTS_MAX (counted, never silent)
        self.arrivals: list[
            dict
        ] = []  # the stream targets as they arrived (`arrived`); written to the tape only, never the document's events
        self.aux: list[
            tuple[float, int, str]
        ] = []  # the ESP's AUX lines as the link filed them (host s, seq, text: the plate IMU's raw samples,
        # its `imu cfg` answers, its boots), while tapped (`_aux`); written to the tape only (#423)
        self._heard = None  # the link's AUX listener (host/machine/espaux.py Heard) this recording taps, while attached
        self._stream, self._at = (
            None,
            None,
        )  # the vision stream (host/camera/visionstream.py: where camd's detections reach the hub) this recording taps, while
        # attached, and the link clock's monotonic -> link s (the runner's): camd's frames are on the host's monotonic clock, the tape's times are link s
        self.cam_frames = 0  # camd's detections kept (`cam_tap`)
        self.video_s, self._video = (
            video_s,
            None,
        )  # camd's video of the run while it is on, at most video_s long (host/served/recvideo.py); None: none
        self._runner, self._mark, self._log = None, None, None
        self._end = None  # the runner's counters as the ticks' tap left this recording (`_tape_over`)
        self.gives_way = False  # over, and the next recording takes the streams' taps from it (`detach`)
        self.imu: recimu.ImuStream | None = (
            None  # the ESP's IMU stream this recording holds: started at attach, stopped at detach (host/served/recimu.py)
        )
        self._tee_lock = threading.Lock()  # the log's observer runs on whichever thread logged
        self.motion: Motion | None = None  # the automatic recording's: only what it spans is written
        self.await_kind: str | None = None  # a session recording's start marker: nothing before it is kept (#557)

    def ticks(self) -> int:
        return self.tap.ticks()

    def writable(self) -> bool:
        """Two ticks at distinct host times (Recorder.spaced): a recording with no sample period is no file (save_soon refuses it)."""
        return self.tap.spaced()

    def tee(self, ev: dict) -> None:
        """One event-log line, kept (the log's observer). With a start marker named, nothing before the marker is kept: a line another
        thread logged while the recording attached can reach the observer first, and the tape must begin at its marker (#557)."""
        if ev["kind"] in TEE_SKIP:
            return
        with self._tee_lock:
            if self.await_kind is not None:
                if ev["kind"] != self.await_kind:
                    return
                self.await_kind = None
            if len(self.events) >= EVENTS_MAX:
                self.events_dropped += 1
            else:
                self.events.append(ev)

    def arrived(self, t: float, ask, target: list, omega: float | None = None) -> None:
        """A stream target as it reached the host (host/session/streamverb.py; link s, the page's command count `ask`: its gaps are the
        targets the inbox coalesced away, or refused ones; `omega`, the bandwidth it set, None: none). Kept apart from the log's lines,
        under its own cap (#390: ~60 a second)."""
        with self._tee_lock:
            if len(self.arrivals) >= ARRIVALS_MAX:
                self.meta["stream_in_dropped"] = self.meta.get("stream_in_dropped", 0) + 1
            else:
                self.arrivals.append({"t": t, "kind": "stream_in", "ask": ask, "target": target, "omega": omega})

    def _aux(self, now: float, m) -> None:
        """One AUX line as the link's reader filed it (Heard's tap: the reader's thread), kept under AUX_MAX. The ESP's heartbeat is not kept:
        50 lines a second with no sample (espaux.is_beat); with it the IMU's 200 Hz would fill AUX_MAX after 120 s, not 150 s."""
        if is_beat(m.text):
            return
        with self._tee_lock:
            if len(self.aux) >= AUX_MAX:
                self.meta["aux_dropped"] = self.meta.get("aux_dropped", 0) + 1
            else:
                self.aux.append((now, m.seq, m.text))

    def cam_tap(self, d: dict) -> None:
        """One camd detection (VisionStream.tap: the stream's thread, once the judge has placed it or not) as a camera frame of the run: the board's corners at
        their ChArUco ids, the arrival and the exposure in link s (the runner's clock), and the plate pose the judge gave (None: not placed or a poor fit). It
        goes into the Recorder's own frame list, so the tape writes it as the tick's frames are written (#423: no second reader of the camera, no second writer)."""
        assert self._at is not None
        ids = np.asarray(d["ids"], int)
        t_ready, t_exp = float(self._at(d["mono"])), float(self._at(d["t_exp"]))
        px = pad(ids, np.asarray(d["px"], float).reshape(-1, 2), N_IDS) if len(ids) else None
        pose = None if d["pose"] is None else np.asarray(d["pose"], float)
        with self._tee_lock:
            if (
                px is None and self.tap.ball_head
            ):  # the ball head owns the run's frames: the board stream's empty detections (~15 a second) are not its misses (#608)
                self.meta["camera_empty_skipped"] = self.meta.get("camera_empty_skipped", 0) + 1
            elif self.cam_frames >= CAM_MAX:
                self.meta["camera_dropped"] = self.meta.get("camera_dropped", 0) + 1
            else:
                self.cam_frames += 1
                self.tap.frame_seen(t_ready, px, t_exp, pose)

    def attach(self, host, machine, runner=None, log=None, camera=None, *, ball: str | None = None) -> None:
        """Tap `host`; with `runner` (host/served/rtrun.py) also its sent angles, the loop's counters from here, and the rate. The machine's
        firmware id and config crc as the G474 last reported them (what the run is a run of). With `log` (the session's EventLog) its lines are
        kept too (a session recording: the modes, moves and power changes between the ticks). With `camera` (the hub's vision stream, `camera_of`) a REAL
        machine's camd detections are kept as the run's camera frames (`meta.camera`); a simulated machine has none (its frames are the virtual camera's,
        made when the tape is: host/served/simcam.py), and without a runner there is no link clock to put them on. `ball` is the hub's ball (hw/ball.py
        BALLS key) the run is a run of, kept as meta.ball_type (`meta.ball` is a Balance trial's verdict): the tapes do not otherwise say which ball
        was on the plate (#1279); None is recorded as unknown."""
        msg = machine.msg
        self.meta |= {
            "ball_type": ball,
            "fw": None if msg is None else int(msg.fw),
            "cfg": None if msg is None else int(msg.cfg),
            "calibration_sha": tape.calibration_identity()["calibration_sha"],
            **_legs_meta(host),
            **_fault_meta(machine),
        }  # the calibration the run starts with (as the legs' arm); read first: nothing is tapped if it fails
        self._host = host
        self.t0 = host.t
        try:
            if log is not None:
                self._log, log.observer = log, self.tee
            self.tap.attach(host, machine)
            link = machine.link  # (None: no device)
            heard = (
                None if link is None else link.on_aux
            )  # (the link's espaux.Heard: the real and the emulated machine alike, realsession.py hear)
            if heard is not None and hasattr(heard, "tap"):
                _refuse_held(heard.tap, "the ESP's AUX lines")
                self.meta["imu_cfg"] = (
                    heard.cfg
                )  # the IMU's ranges as the run begins (its last `ok imu` answer; None: none heard yet; a range set later is its own aux line)
                self._heard, heard.tap = heard, self._aux
            if camera is not None and runner is not None and not self.simulated():
                _refuse_held(camera.tap, "the camera's detections")
                self.meta["camera"] = {
                    "source": "camd",
                    "tau_s": camera.tau,
                    "tau_sd_s": None if math.isnan(camera.tau_sd) else camera.tau_sd,
                }
                self._stream, self._at, camera.tap = camera, runner.clock.at_monotonic, self.cam_tap
                self._start_video()
            if runner is not None:
                # the counters at the tap's switch, not a mark taken apart from it: the daemon's tape comes on a thread of its own (#1528)
                self._runner, self._mark = runner, runner.set_recording(self.sent, self.tap, self._tape_over)
                self.meta["rate"] = float(runner.rate)
            self._start_imu(machine)
        except BaseException:  # all or nothing: a failed attach leaves no tap, observer or sent log behind (the caller refuses the recording)
            self._unwind(host)
            raise

    def _unwind(self, host) -> None:
        """Undo what attach installed, in reverse: the tap's wrappers, the log's observer, the runner's sent log."""
        host.__dict__.pop(
            "tick", None
        )  # (as detach: the tap's wrappers were instance attributes over the class's methods)
        host.__dict__.pop("frame", None)
        if self._log is not None:
            self._log.observer, self._log = None, None
        self._stop_video()
        self._untap()
        if self._runner is not None:
            self._runner.set_recording(None, None)
            self._runner, self._mark = None, None
        self._stop_imu()

    def detach(self, follows: bool = False) -> None:
        """Off the host, under the tick's lock. The daemon's ticks, the ESP's lines and the camera's detections come on threads of their own, which do
        not wait for that lock. With `follows`, another recording attaches before the lock is let go: those three stay on this one until that one takes
        each in one switch, so none that comes between is lost (#1959); `let_go` ends what it did not take."""
        self.gives_way = follows
        host = self._host
        assert host is not None
        host.__dict__.pop("tick", None)  # (the tap's wrappers were instance attributes over the class's methods)
        host.__dict__.pop("frame", None)
        if self._log is not None:
            self._log.observer = None
        self._stop_video()
        self.trim = None if host.trim is None else host.trim.copy()
        self._stop_imu()  # (off the tick's lock: the stop's send waits on a thread of its own, recimu.py)
        if not follows:
            self.let_go()

    def let_go(self) -> None:
        """The end of a detached recording: the streams' taps still on it come off, and the loop's numbers over it are kept (`meta.loop`)."""
        runner = self._runner
        with (
            contextlib.nullcontext() if runner is None else runner.lock
        ):  # (every attach holds it: the taps looked at are the taps cleared)
            self._untap()
            if runner is not None and self._end is None:
                runner.set_recording(None, None)
        if runner is not None and self._mark is not None and "loop" not in self.meta:
            # the loop over this run: lateness (ms), overruns, skipped, ticks, and the computer's load as it ended (host/safety/ladder.py loop_health);
            # its ticks are the ones between the tap's two switches, the span its tape covers (#1528)
            self.meta["loop"] = {**runner.since(self._mark, self._end), "load1": round(os.getloadavg()[0], 2)}

    def _tape_over(self, at) -> None:
        self._end = at

    def _untap(self) -> None:
        """The ESP's lines and the camera's detections, off this recording where they are still on it (ours only)."""
        if self._heard is not None and self._heard.tap == self._aux:
            self._heard.tap = None
        if self._stream is not None and self._stream.tap == self.cam_tap:
            self._stream.tap = None
        self._heard = self._stream = None

    def _start_video(self) -> None:
        if self.video_s is not None:
            self._video = recvideo.Video(self.name, self.video_s)

    def _stop_video(self) -> None:
        if self._video is not None:
            self._video.stop()
            self._video = None

    def _start_imu(self, machine) -> None:
        """The ESP's IMU stream for this run (host/served/recimu.py): started on its own thread, never under the tick's lock. Its answers land in
        meta.imu_stream as the ESP gives them (settle_imu before the meta is sent)."""
        self.imu = recimu.begin(machine)
        if self.imu is not None:
            self.meta["imu_stream"] = self.imu.report

    def _stop_imu(self) -> None:
        """Restore the ESP's IMU stream as the recording found it (a stream it started is stopped; one that was on is left on)."""
        if self.imu is not None:
            self.imu.stop()

    def settle_imu(self) -> None:
        """The stream's answers are in (bounded wait): before the meta is sent to the planner (save_soon)."""
        if self.imu is not None:
            self.imu.settle()

    def simulated(self) -> bool:
        """The machine is the simulated one (its spec `emu`: host/session/machsel.py; its camera frames are the virtual camera's, not camd's)."""
        return str(self.meta.get("machine", "")).split(":")[0] == "emu"

    def run(self) -> RunLog:
        """All it recorded."""
        return self.tap.run()

    def kept(self) -> tuple[RunLog, SentLog, list[dict]]:
        """What its files hold: the run, the sent samples and the event lines, cut to the motion when it was watched. The recording's own start
        and end lines stay, at the cut's edges."""
        run = self.run()
        events = [*self.events, *self.arrivals, *({"t": t, "kind": "aux", "seq": q, "text": x} for t, q, x in self.aux)]
        span = None if self.motion is None else self.motion.span()
        if span is None:
            return run, self.sent, events
        t0, t1 = max(span[0], float(run.tick_t[0])), min(span[1], float(run.tick_t[-1]))
        ends = ("rec_start", "rec_end")
        cut = [{**e, "t": min(max(e["t"], t0), t1)} for e in events if t0 <= e["t"] <= t1 or e["kind"] in ends]
        return run.between(t0, t1), self.sent.between(t0, t1), cut


def make(
    run: RunLog,
    trim: object,
    name: str,
    label: str,
    meta: Mapping[str, Any],
    out: str,
    sent: Sequence[object] | None = None,
    tapes: str | None = None,
    events: Sequence[dict] | None = None,
    events_dropped: int = 0,
) -> dict[str, object]:
    """The recording's files, made in the run-files child (RunFiles.make; `meta.kind` is the tape's run kind: script, or session): the tape (the record: an exclusive write, a name
    taken is a FileExistsError), then the hwc.run/1 document exported from it (host/served/tape_export.py export; the run list, index JSON,
    made again) -> {name, path, samples}. The header's provenance (tape.PROVENANCE_KEYS) comes from the tape's builder; its calibration_sha
    is the one ServedRecording.attach read when the run began (meta), not the file at write time. `out` and `tapes` (default: this process's paths.tapes_dir()) are the
    session's folders, passed in: the child's environment is the hub's at its start, not the session's (2026-11-30: a test's
    SP2_STATE_DIR set later sent its tape elsewhere and the recording never came)."""
    from host.served.tape_export import export  # lazy: keeps host.server startup unchanged

    out_dir = Path(out)
    tpath = runbundle.tape_file(name, None if tapes is None else Path(tapes))
    if tpath.exists():  # (the writer refuses its own file; this refuses one of the same name from before MCAP too)
        raise FileExistsError(f"{tpath}: a recording of that name is there")
    tpath.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    # each key once: the provenance keys go to tape.header's top level, `ended` and `loop` to the end line, the rest of the recording's meta
    # to the header's `meta` (tape.run_meta reads it back; the export composes the document's meta from all three)
    run_meta = {k: v for k, v in meta.items() if k not in TAPE_OWNED}
    if (
        str(meta.get("machine", "")).split(":")[0] == "emu"
    ):  # a simulated machine: its camera frames are the virtual camera's, made here (host/served/simcam.py)
        from host.served.simcam import virtual_frames  # lazy: its FK and camera model load in the worker

        run, run_meta["camera"] = virtual_frames(run)
    run_meta = json_safe(run_meta)
    hdr = tape.header(
        str(meta.get("kind", "script")),
        channels=SCRIPT_CHANNELS,
        machine=meta["machine"],
        scale=None,
        hz=meta.get("rate"),
        fw=meta.get("fw"),
        cfg=meta.get("cfg"),
        calibration_sha=meta.get("calibration_sha"),
        rig=meta.get("rig"),
        name=name,
        label=label,
        meta=run_meta,
    )
    write_run(
        tpath,
        hdr,
        run,
        trim=trim,
        loop=json_safe(meta.get("loop")),
        ended=meta.get("ended"),
        sent=sent,
        events=events,
        events_dropped=events_dropped,
    )
    res = export(tpath, out_dir, name)
    return {"name": name, "path": res["path"], "samples": res["samples"], "tracking": res["tracking"]}
