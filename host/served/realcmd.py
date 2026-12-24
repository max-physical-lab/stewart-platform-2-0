"""The real machine's commands (host/served/reallive.py): what a page may send, who may, and what each does.

Everyone watches; the lease (hwc.serve.lease; the rules both sessions apply: host/session/leasing.py) says who commands. Stop and a script's
Stop are every page's. Anything else is taken from the page that holds the lease, or from any page while nobody holds it (that page
then does); a `claim` takes or renews it (a client driving the machine sends one each leaseRenewS). A page refused is told who has
control and the way out.

`admit` is host/session/policy.py's admit_common with the device check (an absent G474). `run` executes on a command thread (the machine answers
a power action within REPLY_TIMEOUT: never on the server loop): the lease is looked at again first (leasing.run_refusal), then the verb's handler from
REAL_HANDLERS (one per verb row; a type's serves its rows), whose actions are host/served/realsession.Session's own, nothing new."""

from __future__ import annotations

import base64
import binascii

from host.base.poseio import as_pose
from host.calrun import calhandlers, calrecord, camdctl
from host.camera import camproxy
from host.emu import emureset, emutime, emuworld
from host.session import leasing, powerverb, scriptverb, settle, streamverb
from host.contract import verbs
from host.link import stopnote
from . import emuadmit, idlepark
from host.machine import fan as fanmod, light as lightmod
from host.machine.absent import AbsentMachine
from host.machine.machine import DiagRefused
from host.served import (
    jobs,
    realball,
    recimu,
    realsense,
    realmodes,
    realmove,
    realreads,
    realrecord,
    realroutines,
    realruns,
    realscripts,
    realsessionrec,
    realtarget,
    routinerun,
    runbundle,
    runfiles,
)
from host.session import modegate
from host.session.basicmodes import cut
from host.contract.modereg import TRIAL_MODES, RUNS
from host.session.policy import admit_common
from host.world.actions import BALL_ACTIONS, DISTURB_ACTIONS


def admit(live, msg, page) -> bool | str:
    """True: queue it; False: refused here (said to its page); "claimed" / "acted": acted on at once (a claim; an emulator's pause; a read)."""
    verdict = _admit(live, msg, page)
    return "acted" if verdict is True and realreads.offload(live, msg, page) else verdict


def _admit(live, msg, page) -> bool | str:
    _, spec = live.snapshot()
    verdict = admit_common(live, msg, page, spec.kind, live.policy, device=_device)
    if (
        isinstance(msg, dict) and msg.get("type") == "power" and msg.get("action") == "stop"
    ):  # (a malformed command is admit_common's refusal above) who presses it, for the record of what stopped the machine (#777)
        msg[stopnote.BY] = stopnote.client(leasing.role(live, page), msg.get("who") or leasing.who(live, page))
    if verdict is None and (why := live.recal.refusal(msg, live.policy, is_stop(msg))) is not None:
        live._out(refused(msg, why, page))
        return False
    if verdict is not None or spec.kind != verbs.EMU:
        return True if verdict is None else verdict
    try:
        return emuadmit.admit(
            live, msg
        )  # the emulated machine's time: its pause, and what a paused one takes (host/served/emuadmit.py)
    except ValueError as e:
        live._out(refused(msg, str(e), page))
        return False


def is_stop(msg: dict) -> bool:
    v = verbs.find(msg)
    return v is not None and v.stop


def _device(live, msg, v) -> str | None:
    """An absent machine (host/machine/absent.py): nothing that drives or calibrates."""
    m = live.snapshot()[0].machine
    if isinstance(m, AbsentMachine) and v is not None and v.needs_device:
        return f"no_device: {m.why}: the G474 is not plugged in (the frames say so)"
    return None


def refused(msg, why: str, page, code: str | None = None) -> dict:
    """A refused command's answer to its page (re its type: the page routes by it; `code`: the refusal's own, host/base/refused.py)."""
    return verbs.refusal(msg, why, page, "real", code)


def mode(live, name: str, msg: dict | None = None, page=None) -> None:
    """A mode (host/session/modegate.py says which may run): idle holds; move and script hold with their label (Go and Run need no mode
    switch: modeless; balance is a real trial (host/served/realmodes.py start: its secs, scale and record); the rest is refused with what it misses."""
    if name in TRIAL_MODES:
        realmodes.start(live, page, msg or {"mode": name})
        return
    realmodes.at_of(
        (msg or {}).get("at"), name
    )  # (`at` is a balance trial's: on another mode it was dropped silently, the ball not set down, `ok` said)
    if why := modegate.refusal(modegate.report(live, live.ready.revs), name):
        raise ValueError(why)
    s = live.snapshot()[0]
    if name == "idle":
        s.set_mode("idle")
        live.hold()
    elif name in RUNS:
        s.require_on(settle=True)
        cut(s.host, f"mode {name}")
        live.hold(label=name)
    else:
        raise ValueError(f"mode {name!r}: one of {list(modegate.MODES)}")


def fw_log(live, page, msg: dict) -> None:
    """fw.log: the console text of the G474, read with the reader held and the drives off (RtMachine.diag). Refused with its code
    (streaming, no_link, busy) as a ValueError, which the page gets as a refusal."""
    try:
        got = live.session.machine.diag(float(msg.get("wait", 1.0)))
    except DiagRefused as e:
        raise ValueError(str(e)) from e
    live._out(
        {"type": "fw", "to": page, **got, "id": msg.get("id"), "ok": True, "data": got}
    )  # (id/ok/data: the answer convention
    # host.client ask waits on, host/calrun/calreads.py answer; the page reads text/complete at the top level)


def fw(live, page, msg: dict) -> None:
    """fw.log / fw.settle: the G474's console, and the plate released and at rest before a planned reset (host/session/settle.py: never refused, it says what it did)."""
    if msg.get("action") == "settle":
        got = settle.settle(
            live,
            lambda: powerverb.power(live, {"type": "power", "action": "release"}),
            float(msg.get("wait", settle.SETTLE_WAIT_S)),
        )
        live._out({"type": "fw", "to": page, "id": msg.get("id"), "ok": True, "data": got})
        return
    fw_log(live, page, msg)


def _stream_hold(live, page, m) -> dict:
    """`esp hold`: this connection's share of the IMU stream (recimu.begin, the recording's and the drive's hold alike), registered
    on the lease so the connection's end gives it back (`leasing.on_page`)."""
    if live.lease is None:
        raise ValueError("esp hold: this session has no lease to hold the stream on")
    if leasing.imu_hold(live.lease, page) is not None:
        raise ValueError("esp hold: this connection already holds the IMU stream: `esp release` first")
    hold = recimu.begin(m)
    if hold is None:
        raise ValueError("esp hold: this machine has no ESP IMU stream to hold (no ESP link)")
    leasing.hold_imu(live.lease, page, hold)
    return {"held": True}


def _stream_release(live, page) -> dict:
    """`esp release`: this connection's share given back and its stop settled (bounded), so the answer is the stream's state."""
    hold = leasing.pop_imu_hold(live.lease, page)
    if hold is None:
        return {"held": False, "released": False}
    hold.stop()
    hold.settle()
    return {"held": False, "released": True}


def _imu_stream_switch(text: str) -> bool:
    """Whether `text` switches the ESP's IMU stream, parsed the way the ESP parses it (firmware/esp32c3-link/src/imu.cpp
    `imu_command`: after the subcommands it does `sscanf(c, "imu %lu", &hz) == 1` — a leading unsigned parses with an optional
    sign and stops at the first non-digit, so `imu -1`, `imu +5`, `imu 200Hz` and `imu 0 junk` all switch, and the format's
    space takes any amount of whitespace, none included (`imu200` switches too). The subcommands (`imu` alone, `imu id`,
    `imu cfg …`, `imu rate <query>`, `imu avg <n>`) have no digit-led rate word and do not switch. The head word is matched
    case-insensitively (and the text split on any whitespace): what is typed as a stream switch is refused whatever case or
    spacing a firmware build would accept."""
    w = text.split()
    if not w:
        return False
    head = w[0].lower()
    if head == "imu":
        arg = w[1] if len(w) > 1 else ""
    elif head.startswith("imu"):
        arg = w[0][3:]  # (`imu200`: the rate word glued to the head, as the ESP's sscanf reads it)
    else:
        return False
    if arg[:1] in ("+", "-"):
        arg = arg[1:]
    return bool(arg) and arg[0] in "0123456789"


def esp(live, page, msg: dict) -> None:
    """esp.send / esp.flash / esp.lines / esp.hold / esp.release: the ESP32-C3 behind the G474 (RtMachine.esp, esp_flash:
    host/machine/espaux.py, espota.py; the stream's hold: host/served/recimu.py); a refusal is a ValueError."""
    m = live.session.machine
    if msg.get("action") == "send":
        text = str(msg.get("text", ""))
        if _imu_stream_switch(text):
            raise ValueError(
                f"esp send: {text!r} would switch the ESP32-C3's IMU stream, whose one owner is the hub's stream share: "
                "hold it with `esp hold` and give it back with `esp release` (a hold also ends when this connection closes)"
            )
        got = m.esp(text, float(msg.get("wait", 0.5)))
    elif msg.get("action") == "hold":
        got = _stream_hold(live, page, m)
    elif msg.get("action") == "release":
        got = _stream_release(live, page)
    elif msg.get("action") == "flash":
        try:
            image = base64.b64decode(str(msg.get("image", "")), validate=True)
        except binascii.Error as e:
            raise ValueError(f"esp flash: the image is not base64 ({e})") from e
        got = m.esp_flash(image)
    else:
        got = {"lines": m.esp_lines(int(msg.get("n", 20)))}
    live._out({"type": "esp", "to": page, "id": msg.get("id"), "ok": True, "data": got})


def power_verb(live, page, msg: dict) -> None:
    """power.*: host/session/powerverb.py, the one handler; `motor` is answered to the asking page with the state the G474 answers."""
    got = powerverb.power(live, msg, page)
    if msg.get("action") == "stop" and (watch := live.planning) is not None:
        watch.cancel()  # (what is being certified would be refused at its install: the Stop frees the command thread now, not when the walk ends)
    if msg.get("action") == "enable":
        live.idle.taken(live.admitted_epoch())
    if msg.get("action") == "motor":
        live._out({"type": "power", "action": "motor", "to": page, "id": msg.get("id"), "ok": True, "data": got})


def fan(live, page, msg: dict) -> None:
    """fan.set / fan.get: the cooling fan on the G474 (host/machine/fan.py); answered to the asking page with the board's state; a refusal is a ValueError."""
    m = live.session.machine
    got = fanmod.set_level(m, float(msg["level"])) if msg.get("action") == "set" else fanmod.get(m)
    live._out({"type": "fan", "action": msg.get("action"), "to": page, "id": msg.get("id"), "ok": True, "data": got})


def light(live, page, msg: dict) -> None:
    """light.set / light.get: the lamp on the G474 (host/machine/light.py), answered to the asking page with the board's level; a set also
    records the level asked (host/safety/lampwant.py; `live`: a slider on its way, for this run only), so a G474 reset gets it back, and says `unsaved` when the record could not be written."""
    m = live.session.machine
    if msg.get("action") == "set":
        got = lightmod.set_level(m, float(msg["level"]))
        if (why := powerverb.asked_lamp(live.session, got["level"], keep=not msg.get("live"))) is not None:
            got = {**got, "unsaved": why}
    else:
        got = lightmod.get(m)
    live._out({"type": "light", "action": msg.get("action"), "to": page, "id": msg.get("id"), "ok": True, "data": got})


def ladder(live, page, msg: dict) -> None:
    live._out({"type": "ladder", "to": page, "id": msg.get("id"), "ok": True, "data": realmodes.ladder_status(live)})


def readiness(live, page, msg: dict) -> None:
    live._out({"type": "readiness", "to": page, **modegate.report(live, live.ready.revs)})


def mode_verb(live, page, msg: dict) -> None:
    mode(live, str(msg.get("mode")), msg, page)


def script(live, page, msg: dict) -> None:
    """A saved routine runs (host/served/realscripts.py, always recorded: `record` below); pause and resume hold or go on (scriptverb)."""
    if msg.get("action") is None:
        record(live, page, msg)
    else:
        scriptverb.pause(live, msg["action"])


def stop_script(live, page, msg: dict) -> None:
    """`stopScript`: the running script stops where the machine is (host/served/realscripts.py)."""
    realscripts.stop(live)


def move(live, page, msg: dict) -> None:
    """Go: the platform's certified move (host/served/realmove.py)."""
    realmove.start(live, page, msg)


def ranges(live, page, msg: dict) -> None:
    """{type: ranges, pose, box?}: the sliders' intervals at a pose, off the wall it is walked on (host/safety/wallgate.py), answered to this
    page later. `box` is [lo, hi], the sliders' tracks (no walk past them)."""
    if live.wall is None:
        raise ValueError("ranges: the motion space is unavailable")
    box = msg.get("box")
    live.wall.ranges(page, as_pose(msg["pose"]), None if box is None else [as_pose(box[0]), as_pose(box[1])])


def record(live, page, msg: dict) -> None:
    """The platform's `script`: run the saved routine `msg.routine` (name "routine") and record it as <runs_dir>/<record>.json (core.paths)
    (host/served/realrecord.py); refused before anything starts if either fails. A routine is always recorded, under `<routine>-<MMDDHHMMSS>`
    unless `record` (a slug) names it (host/served/routinerun.py): its table is loaded here, once, for the label, the check and the run."""
    _, spec = live.snapshot()
    name = msg.get(
        "name", realscripts.ROUTINE if msg.get("routine") is not None else None
    )  # (`routine` alone says what runs: `run --routine NAME` needs no name)
    if name != realscripts.ROUTINE:
        raise ValueError(
            f"script {name!r}: the machine runs a saved routine, by its name in `routine`: `run --routine {name}` (wire: name {realscripts.ROUTINE!r}, routine {name!r}; "
            "`routines list` names the saved ones, /script.html plans them)"
        )
    loaded = routinerun.resolve(msg)
    realscripts.refuse_running(live)  # (before the name: another name would not start it either)
    if (
        live.recs.session_rec is not None and not realsessionrec.auto(live.recs.session_rec) and not msg.get("record")
    ):  # a session recording is on: its tape holds this run (one bundle, never two taps: refuse_second_tap); the automatic one gives the run its own
        realscripts.start(live, page, loaded, None)
        return
    meta = {
        "script": realscripts.ROUTINE,
        "params": loaded.params,
        **loaded.meta,
        "machine": str(spec),
        **leasing.owner_meta(live, page),
    }  # (the rate: ServedRecording.attach)
    taken = live.recs.names()
    rec = realrecord.ServedRecording(
        msg.get("record") or routinerun.run_name(loaded.name, taken=taken),
        f"{spec} machine: {loaded.script().label}",
        meta,
        taken=taken,
    )
    realmodes.refuse_second_tap(live, rec)  # (drive checks it again under the tick's lock)
    realscripts.start(live, page, loaded, rec)


# calrun.record's served entries (host/calrun/calrecord.py Hub): the script path above, the balance trial, the recording's tape path, the collect
RECORD_HUB = calrecord.Hub(
    script=record,
    tape_path=runbundle.tape_file,
    collect=runfiles.collect_tape,
    capture_homing=realrecord.capture_homing,
)

# the verbs that record through camd (a board or lens record, a filmed run): the readers' camera subscription is dropped before they run
# (host/served/realball.py free_camera): a read never holds control up
CAMERA_VERBS = frozenset(
    {
        ("script", None),
        ("calrun", "record"),
        ("calrun", "lens.record"),
        ("camd", "record"),
        ("camd", "profile"),
    }
)


def camd_verb(live, page, msg: dict) -> dict:
    """`camd record|stop|profile`: camd's control, through the hub (#1212; reads of camd — /status,
    /detections, /snap — stay direct, only control moved: a record or a profile switch reconfigures
    the camera and must not land while the hub records or a reader is subscribed, never mid-motion
    under another holder). Returns camd's answer; its refusal is the ValueError's words."""
    action = msg.get("action")
    if action == "record":
        held = live.recs.recording or live.recs.session_rec
        if held is not None:
            raise ValueError(f"camd record: the hub's recording {held.name} holds the camera: rec end it first")
        args = {"name": msg.get("name"), "mode": msg.get("mode"), "seconds": msg.get("seconds")}
    elif action == "profile":
        health = camproxy.health()
        if health.get("recording") or health.get("video"):
            raise ValueError("camd profile: camd is recording: stop it first")
        if health.get("subscribers"):
            raise ValueError("camd profile: a reader is subscribed to camd (sense/balance): stop the reads first")
        args = {"name": msg.get("name")}
    elif action == "stop":
        args = {"mode": msg.get("mode")}
    else:
        raise ValueError(f"camd: {action!r}: one of record, stop, profile")
    try:
        ans = camdctl.camd_control(action, **args)
    except OSError as e:
        raise ValueError(f"camd {action}: camd is not answering ({type(e).__name__}: {e})") from e
    if not ans.get("ok"):
        raise ValueError(f"camd {action}: {ans.get('msg')}")
    return ans


# the real machine's handlers, one per verb row (or per type, where the type's rows share one): host/verbs.handler_for finds them;
# a verb with no handler here is refused ("not on the real machine yet"), and tests/test_verbs.py pins that every row has one
REAL_HANDLERS = {
    "power": power_verb,
    "mode": mode_verb,
    "target": realtarget.target,
    "ladder": ladder,
    "readiness": readiness,
    "rec": realsessionrec.verb,
    "runs": realruns.verb,
    "routines": realroutines.verb,
    "script": script,
    "stopScript": stop_script,
    "move": move,
    "park": idlepark.park,
    "job": jobs.verb,
    "ranges": ranges,
    "stream": lambda live, page, msg: streamverb.stream(live, page, msg),
    "fw": fw,
    "esp": esp,
    "sense": realsense.sense,
    "camd": camd_verb,
    "fan": fan,
    "light": light,
    "sim.timescale": emutime.timescale,  # (the emulated machine's: its row is on sim and emu; sim.pause is acted on at admission)
    "sim.preview": emuworld.preview,
    "sim.reset": emureset.reopen,  # a new emulator: power-cycled, or a new ball (host/emu/emureset.py)
    "sim.kind": emureset.reopen,  # a throw's predicted flight, to the asking page (nothing thrown)
    **{f"sim.{a}": emuworld.ball for a in BALL_ACTIONS},  # the hand's, on the emulator's world (host/emu/emuworld.py)
    **{f"sim.{a}": emuworld.disturb for a in DISTURB_ACTIONS},  # the world's disturbances, on the emulator's plant
    **calhandlers.REAL,
    "calrun.record": calhandlers.record(RECORD_HUB),
}


def run(live, page, msg: dict) -> None:
    """One admitted command, on a command thread; ValueError / LinkError: refused, nothing changed. The lease is looked at again here:
    the page that sent it may have left, or been taken over, while it waited behind a slow one (leasing.run_refusal says what runs even so).
    That refusal is in the session's log too: a page that left hears no answer."""
    kind = msg["type"]
    try:
        if why := leasing.run_refusal(live, msg, page, live.policy):
            live.session.log.add("command_not_run", re=kind, action=msg.get("action"), page=page, why=why)
            raise ValueError(why)
        handler = verbs.handler_for(REAL_HANDLERS, msg)
        if handler is None:
            raise ValueError(f"{kind}: not on the real machine yet")
        if live.policy.key(msg) in CAMERA_VERBS:
            realball.free_camera(live.session)
        handler(live, page, msg)
    finally:
        realreads.ran(live, page, msg)
