"""A run of the served machine, recorded: the tape (sp2.tape/1) and the replay page's hwc.run/1 document (web/replay.html).

`{type: record, script, name, …}` (host/served/realscripts.py) runs a script and taps the host while it does: host/tapes/runlog.py's Recorder, the
host's own per-tick record, the same on the real, the emulated and the simulated machine. When the script is over (or a Stop, the page
leaving, … ended it: `meta.ended`) the tap is removed under the tick's lock, and the files are made in a child process of their own (`RunFiles.make` below: its
export's peak and its writes are no work for the hub's heap or GIL; the hub sends the run's arrays, as buffers, and waits for the answer).

The tape (runbundle.tape_file, host/tapes/tapeout.py write_run) is the record. The document (`<runs>/<name>.json`) is exported
from that tape by host/served/tape_export.py, the one builder of hwc.run/1 documents, so a recording and its export are one code path."""

from __future__ import annotations

import atexit
import logging
import math
import os
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import Future
from typing import Any
from pathlib import Path

import numpy as np

from core import paths
from host.cal.calhist import LockBusy, flock
from host.emu import geomread
from host.jsonlog import event
from host.base.worker import Worker
from host.machine.realesp import is_beat
from host.served import recimu, recvideo, runbundle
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
TAPE_OWNED = (*tape.PROVENANCE_KEYS, "rate", "ended", "loop")  # written at the header's top level or the end line, not in `meta`


def camera_of(live):
    """The hub's vision stream (host/camera/visionstream.py): where camd's detections reach the hub, and what a recording taps for its camera frames
    (`ServedRecording.attach(camera=)`). None: the hub has no vision calibration."""
    vc = live.vision
    return None if vc is None else vc.stream


def doc_path(name: str) -> Path:
    return paths.runs_dir() / f"{name}.json"


def stamp_name(machine: str, script: str) -> str:
    return f"real-{machine.replace(':', '-').replace('/', '-')}-{script}-{time.strftime('%m%d-%H%M%S')}"


def _legs_meta(host) -> dict:
    """The mechanism section the host's IK was built from, as the recording's `legs_geom` (the export's FK, #931); {} for CAD's legs."""
    geom = host.legs_geom
    return {} if geom is None else {"legs_geom": {geomread.MECH: geom[geomread.MECH]}}


class ServedRecording:
    """The tap on the served machine's host while a script, a trial or a session recording runs (attach and detach under the tick's lock: host/served/realrun.py)."""

    def __init__(self, name: str, label: str, meta: dict, video_s: float | None = None):
        if not paths.RECORD_NAME.match(name) or name in RESERVED:
            raise ValueError(f"record name {name!r}: letters, digits, _ - . (a file name), at most 64, not {sorted(RESERVED)}")
        if runbundle.tape_file(name).exists() or doc_path(name).exists():
            raise ValueError(f"record name {name!r}: a recording of that name is there: choose another")
        self.name, self.label, self.meta, self.trim = name, label, meta, None
        self.t0 = 0.0  # host s the tap began (the frame's elapsed time)
        self._tap, self._host = Recorder(), None
        self.sent = SentLog()  # (link s, crank angles sent) per tick, while the run is on (host/served/realrun.py sent_log)
        self.events: list[dict] = []  # the session's event-log lines while tapped (attach(log=)): what the machine was asked and said, in link s
        self.events_dropped = 0  # lines past EVENTS_MAX (counted, never silent)
        self.arrivals: list[dict] = []  # the stream targets as they arrived (`arrived`); written to the tape only, never the document's events
        self.aux: list[tuple[float, int, str]] = []  # the ESP's AUX lines as the link filed them (host s, seq, text: the plate IMU's raw samples,
        # its `imu cfg` answers, its boots), while tapped (`_aux`); written to the tape only (#423)
        self._heard = None  # the link's AUX listener (host/machine/realesp.py Heard) this recording taps, while attached
        self._stream, self._at = None, None  # the vision stream (host/camera/visionstream.py: where camd's detections reach the hub) this recording taps, while
        # attached, and the link clock's monotonic -> link s (the runner's): camd's frames are on the host's monotonic clock, the tape's times are link s
        self.cam_frames = 0  # camd's detections kept (`cam_tap`)
        self.video_s, self._video = video_s, None  # camd's video of the run while it is on, at most video_s long (host/served/recvideo.py); None: none
        self._runner, self._mark, self._log = None, None, None
        self.imu: recimu.ImuStream | None = None  # the ESP's IMU stream this recording holds: started at attach, stopped at detach (host/served/recimu.py)
        self._tee_lock = threading.Lock()  # the log's observer runs on whichever thread logged

    def ticks(self) -> int:
        return self._tap.ticks()

    def writable(self) -> bool:
        """Two ticks at distinct host times (Recorder.spaced): a recording with no sample period is no file (save_soon refuses it)."""
        return self._tap.spaced()

    def _tee(self, ev: dict) -> None:
        """One event-log line, kept (the log's observer)."""
        if ev["kind"] in TEE_SKIP:
            return
        with self._tee_lock:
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
        50 lines a second with no sample (realesp.is_beat); with it the IMU's 200 Hz would fill AUX_MAX after 120 s, not 150 s."""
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
                px is None and self._tap.ball_head
            ):  # the ball head owns the run's frames: the board stream's empty detections (~15 a second) are not its misses (#608)
                self.meta["camera_empty_skipped"] = self.meta.get("camera_empty_skipped", 0) + 1
            elif self.cam_frames >= CAM_MAX:
                self.meta["camera_dropped"] = self.meta.get("camera_dropped", 0) + 1
            else:
                self.cam_frames += 1
                self._tap.frame_seen(t_ready, px, t_exp, pose)

    def attach(self, host, machine, runner=None, log=None, camera=None) -> None:
        """Tap `host`; with `runner` (host/served/realrun.py) also its sent angles, the loop's counters from here, and the rate. The machine's
        firmware id and config crc as the G474 last reported them (what the run is a run of). With `log` (the session's EventLog) its lines are
        kept too (a session recording: the modes, moves and power changes between the ticks). With `camera` (the hub's vision stream, `camera_of`) a REAL
        machine's camd detections are kept as the run's camera frames (`meta.camera`); a simulated machine has none (its frames are the virtual camera's,
        made when the tape is: host/served/simcam.py), and without a runner there is no link clock to put them on."""
        msg = machine.msg
        self.meta |= {
            "fw": None if msg is None else int(msg.fw),
            "cfg": None if msg is None else int(msg.cfg),
            "calibration_sha": tape.calibration_identity()["calibration_sha"],
            **_legs_meta(host),
        }  # the calibration the run starts with (as the legs' arm); read first: nothing is tapped if it fails
        self._host = host
        self.t0 = host.t
        try:
            if log is not None:
                self._log, log.observer = log, self._tee
            self._tap.attach(host, machine)
            link = machine.link  # (None: no device)
            heard = None if link is None else link.on_aux  # (the link's realesp.Heard: the real and the emulated machine alike, realsession.py hear)
            if heard is not None and hasattr(heard, "tap"):
                if heard.tap is not None:  # (one recording at a time: the session's gates; a second would take the first's lines)
                    raise RuntimeError("another recording holds the ESP's AUX lines")
                self.meta["imu_cfg"] = (
                    heard.cfg
                )  # the IMU's ranges as the run begins (its last `ok imu` answer; None: none heard yet; a range set later is its own aux line)
                self._heard, heard.tap = heard, self._aux
            if camera is not None and runner is not None and not self.simulated():
                if camera.tap is not None:  # (one recording at a time, as the AUX lines')
                    raise RuntimeError("another recording holds the camera's detections")
                self.meta["camera"] = {"source": "camd", "tau_s": camera.tau, "tau_sd_s": None if math.isnan(camera.tau_sd) else camera.tau_sd}
                self._stream, self._at, camera.tap = camera, runner.clock.at_monotonic, self.cam_tap
                self._start_video()
            if runner is not None:
                self._runner, self._mark = runner, runner.mark()
                runner.sent_log = self.sent
                self.meta["rate"] = float(runner.rate)
            self._start_imu(machine)
        except BaseException:  # all or nothing: a failed attach leaves no tap, observer or sent log behind (the caller refuses the recording)
            self._unwind(host)
            raise

    def _unwind(self, host) -> None:
        """Undo what attach installed, in reverse: the tap's wrappers, the log's observer, the runner's sent log."""
        host.__dict__.pop("tick", None)  # (as detach: the tap's wrappers were instance attributes over the class's methods)
        host.__dict__.pop("frame", None)
        if self._log is not None:
            self._log.observer, self._log = None, None
        if self._heard is not None:
            if self._heard.tap == self._aux:  # (ours only)
                self._heard.tap = None
            self._heard = None
        self._untap_camera()
        if self._runner is not None:
            self._runner.sent_log, self._runner, self._mark = None, None, None
        self._stop_imu()

    def detach(self) -> None:
        host = self._host
        assert host is not None
        host.__dict__.pop("tick", None)  # (the tap's wrappers were instance attributes over the class's methods)
        host.__dict__.pop("frame", None)
        if self._log is not None:
            self._log.observer = None
        if self._heard is not None and self._heard.tap == self._aux:  # (ours only)
            self._heard.tap = None
        self._untap_camera()
        self.trim = None if host.trim is None else host.trim.copy()
        if self._runner is not None:
            self._runner.sent_log = None
            # the loop over this run: lateness (ms), overruns, skipped, ticks, and the computer's load as it ended (host/safety/ladder.py loop_health)
            self.meta["loop"] = {**self._runner.since(self._mark), "load1": round(os.getloadavg()[0], 2)}
        self._stop_imu()  # (off the tick's lock: the stop's send waits on a thread of its own, recimu.py)

    def _start_video(self) -> None:
        if self.video_s is not None:
            self._video = recvideo.Video(self.name, self.video_s)

    def _untap_camera(self) -> None:
        if self._video is not None:
            self._video.stop()
            self._video = None
        if self._stream is not None and self._stream.tap == self.cam_tap:  # (ours only)
            self._stream.tap = None
        self._stream = None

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
        return self._tap.run()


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
    write_run(tpath, hdr, run, trim=trim, loop=json_safe(meta.get("loop")), ended=meta.get("ended"), sent=sent, events=events, events_dropped=events_dropped)
    res = export(tpath, out_dir, name)
    return {"name": name, "path": res["path"], "samples": res["samples"], "tracking": res["tracking"]}


# The run-files child (#486): a save and a replay-list remake run in a child process of their own, not on the hub's heap. Lazy: no child until a save.
IDLE_S = 1.0  # s a child is kept after its last word: nobody waits on one (below the worker's MIN_IDLE_S, which is for a child whose build an operator
# waits for). A save retires its child itself, before the next export may start
SAVE_JOIN_S = 150.0  # s the shutdown waits for the run exports in flight: the lock's wait (EXPORT_WAIT_S) and a 90 s run's own export (~10 s) with room
EXPORT_WAIT_S = 120.0  # s a save waits for the other hub's export before going ahead beside it: a 90 s run's export takes ~10 s
_RUNFILES_LOCK = threading.Lock()
_RUNFILES: Worker | None = None


def runfiles_worker() -> Worker:
    """The process's one run-files worker (lazy: created on the first save, which starts no child until its call)."""
    global _RUNFILES
    with _RUNFILES_LOCK:
        if _RUNFILES is None:
            _RUNFILES = Worker("host.served.realrecord:RunFiles", idle=IDLE_S)
            atexit.register(close_runfiles)
        return _RUNFILES


def close_runfiles() -> None:
    """Ends the worker and its child (the process's exit; a test module's end). The next save makes another."""
    global _RUNFILES
    with _RUNFILES_LOCK:
        w, _RUNFILES = _RUNFILES, None
    if w is not None:
        w.close()


def collect_tape(tape: str, dest: str, holds: bool) -> Future:
    """host/calrun/calmarks.py collect in the run-files child: it reads a tape whole, so not on the hub (#872)."""
    return runfiles_worker().call("collect", tape, dest, holds)


class RunFiles:
    """The run-files child's state (host/base/worker.py): the methods a save, a replay-list remake and a calibration collect call."""

    uncancellable = frozenset(
        {"make", "reindex"}
    )  # a Stop's cancel mark (an id high-water mark) must not skip these when they queue behind a longer call: a run's files would be lost

    def make(
        self,
        call,
        run,
        trim: object,
        name: str,
        label: str,
        meta: dict[str, object],
        out: str,
        sent: Sequence[object] | None = None,
        tapes: str | None = None,
        events: list[dict] | None = None,
        events_dropped: int = 0,
    ) -> dict[str, object]:
        return make(run.unwire(), trim, name, label, meta, out, sent, tapes, events, events_dropped)

    def reindex(self, call, out: str) -> None:
        """The replay page's list of the runs folder made again (hwc parses every document of it)."""
        from host.served.tape_export import reindex  # lazy: its IK and FK load in the child

        reindex(Path(out))

    def collect(self, call, tape: str, dest: str, holds: bool) -> dict[str, str]:
        """A finished recording's tape made the analyser's file (host/calrun/calmarks.py collect)."""
        from host.calrun import calmarks  # lazy: its routine store loads in the child

        return calmarks.collect(tape, dest, holds)


def save_soon(live, rec: ServedRecording, ended: str) -> None:
    """The file is made in the run-files child (`make`), told to the pages when it is written, or why not (a recording that cannot be made is
    told, not the session's end). Here only the run's arrays are taken from the tap. The one rule for every kind of recording (a session's,
    a script's, a trial's; #554): one with no sample period (fewer than two ticks, or all at one host time) is said to the page and nothing is
    written, as the exporter cannot take a period from it."""
    if not rec.writable():
        live._out(
            {
                "type": "error",
                "record": rec.name,  # (the recording this ends: host/client waits for it, #890)
                "message": f"record {rec.name}: fewer than two ticks at distinct host times were recorded (the machine's loop was not running): nothing written",
            }
        )
        return

    live.recs.saving.add(rec.name)  # (a delete of it waits: realruns.delete)
    try:
        rec.settle_imu()  # (off the tick's lock: save_soon is called after it is released)
        args = (
            rec.run().wire(),  # (its frame lists packed: what the child is sent)
            rec.trim,
            rec.name,
            rec.label,
            {**rec.meta, "ended": ended, "rig": live.rig_kind},
            str(paths.runs_dir()),
            rec.sent,
            str(paths.tapes_dir()),
            [*rec.events, *rec.arrivals, *({"t": t, "kind": "aux", "seq": q, "text": x} for t, q, x in rec.aux)],
            rec.events_dropped,
        )
        saver = threading.Thread(target=_save, args=(live, rec.name, ended, args), name="run export", daemon=True)
        live.recs.savers[:] = [t for t in live.recs.savers if t.is_alive()] + [saver]  # (the shutdown joins them: a recording is not a daemon's to lose)
        saver.start()
    except Exception as e:  # noqa: BLE001 told on the page with the record's name
        live.recs.saving.discard(rec.name)
        live._out({"type": "error", "record": rec.name, "message": f"record {rec.name}: {type(e).__name__}: {e}"})


def join_saves(live) -> None:
    """The run exports still running at the shutdown get SAVE_JOIN_S together (a save waits up to EXPORT_WAIT_S for the other hub's export, then
    writes: both are covered), so the recordings are on disk before the port is let go."""
    end = time.monotonic() + SAVE_JOIN_S
    for t in list(live.recs.savers):
        t.join(max(0.0, end - time.monotonic()))


def _make_in_turn(args: tuple) -> dict[str, object]:
    """The files of one run, one export at a time on this machine (#621): the SIM and REAL hubs share the state folder, and two writer children at
    once put their two trees at 1.88 GB together (heavy-use target 1.5 GB). A lock held past EXPORT_WAIT_S is gone past: no recording is lost to it."""

    def make_files() -> dict[str, object]:
        worker = runfiles_worker()
        try:
            return worker.call("make", *args).result()
        finally:
            worker.retire()  # inside the lock: a finished child holds ~160 MB until it exits, which the other hub's export must not stack on

    try:
        with flock(paths.state_dir() / "export.lock", EXPORT_WAIT_S, f"{os.getpid()} run export"):
            return make_files()
    except LockBusy as e:
        event(_LOG, logging.WARNING, "export_lock_busy", f"another export still holds the lock after {EXPORT_WAIT_S:g} s ({e}): writing beside it")
        return make_files()


def _save(live, name: str, ended: str, args: tuple) -> None:
    """The "run export" thread of one save: the files made, then the pages told, or why not."""
    try:
        res = _make_in_turn(args)
        live.recs.saving.discard(name)
        live._out({"type": "recorded", **res, "ended": ended})
    except Exception as e:  # noqa: BLE001 told on the page with the record's name
        live.recs.saving.discard(name)
        live._out({"type": "error", "record": name, "message": f"record {name}: {type(e).__name__}: {e}"})
