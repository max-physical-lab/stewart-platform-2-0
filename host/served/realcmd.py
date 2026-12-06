"""The real machine's commands (host/served/reallive.py): what a page may send, who may, and what each does.

Everyone watches; the lease (hwc.serve.lease; the rules both sessions apply: host/session/leasing.py) says who commands. Stop and a script's
Stop are every page's. Anything else is taken from the page that holds the lease, or from any page while nobody holds it (that page
then does); a `claim` takes or renews it (a client driving the machine sends one each leaseRenewS). A page refused is told who has
control and the way out.

`admit` is host/session/policy.py's admit_common with the device check (an absent G474). `run` executes on a command thread (the machine answers
a power action within REPLY_TIMEOUT: never on the server loop): the lease is looked at again first, then the verb's handler from
REAL_HANDLERS (one per verb row; a type's serves its rows), whose actions are host/served/realsession.Session's own, nothing new."""

from __future__ import annotations

import base64
import binascii

from host.calrun import calhandlers, calrecord
from host.emu import emureset, emutime, emuworld
from host.session import leasing, powerverb, rangeverb, scriptverb, streamverb
from host.contract import verbs
from . import emuadmit
from host.machine import realmachine
from host.machine.absent import AbsentMachine
from host.served import realmodes, realmove, realrecord, realroutines, realruns, realscripts, realsessionrec, routinerun
from host.session import modegate
from host.contract.modereg import TRIAL_MODES, RUNS
from host.cranklevel import rigverbs
from host.session.policy import admit_common
from host.world.actions import BALL_ACTIONS, DISTURB_ACTIONS


def admit(live, msg, page) -> bool | str:
    """True: queue it; False: refused here (said to its page); "claimed" / "acted": acted on at once (a claim; an emulator's pause)."""
    _, spec = live.snapshot() if hasattr(live, "snapshot") else (live.session, live.spec)
    verdict = admit_common(live, msg, page, spec.kind, live.rig_kind, live.policy, device=_device)
    if verdict is not None or spec.kind != verbs.EMU:
        return True if verdict is None else verdict
    try:
        return emuadmit.admit(live, msg)  # the emulated machine's time: its pause, and what a paused one takes (host/served/emuadmit.py)
    except ValueError as e:
        live._out(refused(msg, str(e), page))
        return False


def _device(live, msg, v) -> str | None:
    """An absent machine (host/machine/absent.py): nothing that drives or calibrates."""
    m = (live.snapshot()[0] if hasattr(live, "snapshot") else live.session).machine
    if isinstance(m, AbsentMachine) and v is not None and v.needs_device:
        return f"no_device: {m.why}: the G474 is not plugged in (the frames say so)"
    return None


def refused(msg, why: str, page) -> dict:
    """A refused command's answer to its page (re its type: the page routes by it)."""
    return verbs.refusal(msg, why, page, "real")


def mode(live, name: str, msg: dict | None = None, page=None) -> None:
    """A mode (host/session/modegate.py says which may run): idle holds; move and script hold with their label (Go and Run need no mode
    switch: modeless; balance is a real trial (host/served/realmodes.py start: its secs, scale and record); the rest is refused with what it misses."""
    if name in TRIAL_MODES:
        realmodes.start(live, page, msg or {"mode": name})
        return
    if why := modegate.refusal(modegate.report(live, live.ready.revs), name):
        raise ValueError(why)
    s = live.snapshot()[0] if hasattr(live, "snapshot") else live.session
    if name == "idle":
        s.set_mode("idle")
        live.hold()
    elif name in RUNS:
        s.require_on()
        live.hold(keep_label=True)
        with s.runner.lock:
            s.mode = name
    else:
        raise ValueError(f"mode {name!r}: one of {list(modegate.MODES)}")


def shadow(live, msg: dict) -> None:
    """`shadow on|off`: the shadow beside this machine; refused when the session has none (SP2_SHADOW=0)."""
    action = msg.get("action")
    if action not in ("on", "off"):
        raise ValueError(f"shadow: action on or off, not {action!r}")
    feed = live.shadow
    if feed is None:
        raise ValueError("shadow disabled: SP2_SHADOW=0")
    feed.set(action == "on")


def fw_log(live, page, msg: dict) -> None:
    """fw.log: the console text of the G474, read with the reader held and the drives off (RealMachine.diag). Refused with its code
    (streaming, no_link, busy) as a ValueError, which the page gets as a refusal."""
    try:
        got = live.session.machine.diag(float(msg.get("wait", 1.0)))
    except realmachine.DiagRefused as e:
        raise ValueError(str(e)) from e
    live._out({"type": "fw", "to": page, **got, "id": msg.get("id"), "ok": True, "data": got})  # (id/ok/data: the answer convention
    # host.client ask waits on, host/calrun/calreads.py answer; the page reads text/complete at the top level)


def esp(live, page, msg: dict) -> None:
    """esp.send / esp.flash / esp.lines: the ESP32-C3 behind the G474 (RealMachine.esp, esp_flash: host/machine/realesp.py, espflash.py);
    a refusal is a ValueError."""
    m = live.session.machine
    if msg.get("action") == "send":
        got = m.esp(str(msg.get("text", "")), float(msg.get("wait", 0.5)))
    elif msg.get("action") == "flash":
        try:
            image = base64.b64decode(str(msg.get("image", "")), validate=True)
        except binascii.Error as e:
            raise ValueError(f"esp flash: the image is not base64 ({e})") from e
        got = m.esp_flash(image)
    else:
        got = {"lines": m.esp_lines(int(msg.get("n", 20)))}
    live._out({"type": "esp", "to": page, "id": msg.get("id"), "ok": True, "data": got})


def ladder(live, page, msg: dict) -> None:
    live._out({"type": "ladder", "to": page, "ok": True, "data": realmodes.ladder_status(live)})


def readiness(live, page, msg: dict) -> None:
    live._out({"type": "readiness", "to": page, **modegate.report(live, live.ready.revs)})


def mode_verb(live, page, msg: dict) -> None:
    mode(live, str(msg.get("mode")), msg, page)


def script(live, page, msg: dict) -> None:
    """A script: the platform's start (host/served/realscripts.py), or the crank-level rig's (host/session/scriptverb.py, which also takes a
    pause and a resume on either rig). `record` (a slug, or "" for a stamped name) is the platform's recorded run (its file is the platform's)."""
    if live.crank is None and msg.get("action") is None and (msg.get("record") is not None or msg.get("name") == realscripts.ROUTINE):
        record(live, page, msg)
    elif live.crank is None and msg.get("action") not in ("pause", "resume"):
        realscripts.start(live, page, msg.get("name"), msg)
    else:
        scriptverb.script(live, page, msg)


def stop_script(live, page, msg: dict) -> None:
    """`stopScript`: the platform's running script stops where the machine is (host/served/realscripts.py), or the crank-level rig's does."""
    if live.crank is None:
        realscripts.stop(live)
    else:
        scriptverb.stop_script(live, page, msg)


def move(live, page, msg: dict) -> None:
    """Go: the crank-level rig's move (host/cranklevel/rigverbs.py move) on its lock, or the platform's certified move (host/served/realmove.py)."""
    if live.crank is not None:
        epoch = live.admitted_epoch()  # (a dry move starts nothing: the check is for the one that drives, under the lock; check_stop)
        with live.crank.lock:
            if msg.get("dry") is not True:
                live.stops.check(epoch)
            live.crank.note = rigverbs.move(live.crank, msg, epoch)
    else:
        realmove.start(live, page, msg)


def ranges(live, page, msg: dict) -> None:
    """The sliders' intervals at a pose: the simulation's wall (host/served/realwall.py), answered to this page later."""
    rangeverb.ranges(live.wall, page, msg)


def record(live, page, msg: dict) -> None:
    """A script with `record` (a slug, or "" for a stamped name): run `msg.name` and record it as <runs_dir>/<record>.json (core.paths)
    (host/served/realrecord.py); refused before anything starts if either fails. ({type: record} is gone.) A routine is always recorded, under
    `<routine>-<MMDDHHMMSS>` unless `record` names it (host/served/routinerun.py): its table is loaded here, once, for the label, the check and the run."""
    _, spec = live.snapshot() if hasattr(live, "snapshot") else (live.session, live.spec)
    name = realscripts.known(msg.get("name"))
    loaded = routinerun.resolve(msg) if name == realscripts.ROUTINE else None
    if loaded is not None:
        meta = {"script": name, "params": loaded.params, **loaded.meta, "machine": str(spec)}
        label, default = f"{spec} machine: {loaded.script().label}", routinerun.run_name(loaded.name)
    else:
        meta = {"script": name, "params": realscripts.params_for(name, msg), "machine": str(spec)}  # (the rate: ServedRecording.attach)
        label = f"{spec} machine: {realscripts.build(name, meta['params']).label}"  # (the run's own numbers, not the registry's defaults)
        default = realrecord.stamp_name(str(spec), name)
    rec = realrecord.ServedRecording(msg.get("record") or default, label, meta)
    realmodes.refuse_second_tap(live, rec)  # (before the two certifications: drive checks it again under the tick's lock)
    realscripts.start(live, page, name, msg, rec, loaded)


# calrun.record's served entries (host/calrun/calrecord.py Hub): the script path above, the balance trial and the recording's tape path
RECORD_HUB = calrecord.Hub(script=record, mode=realmodes.start, tape_path=realrecord.tape_path)

# the real machine's handlers, one per verb row (or per type, where the type's rows share one): host/verbs.handler_for finds them;
# a verb with no handler here is refused ("not on the real machine yet"), and tests/test_verbs.py pins that every row has one
REAL_HANDLERS = {
    "power": lambda live, page, msg: powerverb.power(live, msg),  # host/session/powerverb.py: the one handler (the recover ladder included)
    "mode": mode_verb,
    "ladder": ladder,
    "readiness": readiness,
    "rec": realsessionrec.verb,
    "runs": realruns.verb,
    "routines": realroutines.verb,
    "script": script,
    "stopScript": stop_script,
    "move": move,
    "ranges": ranges,
    "stream": lambda live, page, msg: streamverb.stream(live, page, msg),
    "fw": fw_log,
    "esp": esp,
    "sim.timescale": emutime.timescale,  # (the emulated machine's: its row is on sim and emu; sim.pause is acted on at admission)
    "sim.preview": emuworld.preview,
    "sim.reset": emureset.reopen,  # a new emulator: power-cycled, or a new ball (host/emu/emureset.py)
    "sim.kind": emureset.reopen,  # a throw's predicted flight, to the asking page (nothing thrown)
    **{f"sim.{a}": emuworld.ball for a in BALL_ACTIONS},  # the hand's, on the emulator's world (host/emu/emuworld.py)
    **{f"sim.{a}": emuworld.disturb for a in DISTURB_ACTIONS},  # the world's disturbances, on the emulator's plant
    "shadow": lambda live, page, msg: shadow(live, msg),
    **calhandlers.REAL,
    "calrun.record": calhandlers.record(RECORD_HUB),
}


def run(live, page, msg: dict) -> None:
    """One admitted command, on a command thread; ValueError / LinkError: refused, nothing changed. The lease is looked at again here:
    the page that sent it may have left, or been taken over, while it waited behind a slow one."""
    kind = msg["type"]
    if not leasing.leads(live, msg, page, live.policy):
        raise ValueError(f"{kind}: page #{page} no longer leads (the lease is {live.lease.holder})")
    handler = verbs.handler_for(REAL_HANDLERS, msg)
    if handler is None:
        raise ValueError(f"{kind}: not on the real machine yet")
    handler(live, page, msg)
