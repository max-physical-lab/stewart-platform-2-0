"""The real machine's commands (host/reallive.py): what a page may send, who may, and what each does.

Everyone watches; the lease (hwc.serve.lease; the rules both sessions apply: host/leasing.py) says who commands. Stop and a script's
Stop are every page's. Anything else is taken from the page that holds the lease, or from any page while nobody holds it (that page
then does); a `claim` takes or renews it (a client driving the machine sends one each leaseRenewS). A page refused is told who has
control and the way out.

`run` executes on a command thread (the machine answers a power action within REPLY_TIMEOUT: never on the server loop); the
actions are host/realsession.Session's own (its release guard, its enable rule), nothing new."""

from __future__ import annotations

from hwc.serve.inbox import refusal

from . import agentarm, calverbs, leasing, modegate, realmachine, realmodes, realmove, realrecord, realscripts, verbs, wire
from host import rigverbs
from .policy import KINDS, REAL_POLICY
from .scripts import ScriptRun


def admit(live, msg, page) -> bool | str:
    """True: queue it; False: refused here (said to its page); "claimed": acted on at once (a claim)."""
    kind = msg.get("type") if isinstance(msg, dict) else None
    act = msg.get("action") if isinstance(msg, dict) else None
    if not isinstance(kind, str) or not isinstance(act, (str, type(None))):
        return _no(live, page, msg, "a command is a JSON object with a string type (and action)")
    if kind not in KINDS:
        return _no(live, page, msg, f"unknown command {kind!r}")
    if why := (verbs.allowed(verbs.find(msg), live.spec.kind, getattr(live, "rig_kind", "platform")) or leasing.gui_refusal(live, msg, page)
               or (kind == "claim" and verbs.find(msg) is None and f"claim: no action {act!r} (none, or take)")):
        return _no(live, page, msg, why)
    if live.absent and kind in NEEDS_DEVICE:  # no device yet (host/absent.py): nothing that drives or calibrates
        return _no(live, page, msg, f"no_device: {live.session.machine.why}: the G474 is not plugged in (the frames say so)")
    if why := agentarm.check(live, msg, page):  # an agent on the real machine: only while the user armed it (13 §A5)
        return _no(live, page, msg, why)
    if kind == "claim":
        return leasing.admit_claim(live, msg, page)
    if kind == "agent":  # agent.arm (a GUI's: gui_refusal above), acted on at once
        try:
            return agentarm.arm(live, msg, page)
        except ValueError as e:
            return _no(live, page, msg, str(e))
    if not leads(live, msg, page):
        return _no(live, page, msg, leasing.not_leading(live, msg))
    return True


NEEDS_DEVICE = frozenset({"power", "mode", "move", "script", "stopScript", "calrun", "stream"})  # the verbs that move or calibrate


def leads(live, msg, page) -> bool:
    """Whether `page` may send this command now (host/leasing.py: a free verb, or the lease nobody's, this page's, or lapsed)."""
    return leasing.leads(live, msg, page, REAL_POLICY)


def refused(msg, why: str, page) -> dict:
    """A refused command's answer to its page (re its type: the page routes by it)."""
    return refusal(msg, why, page, REAL_POLICY)


def _no(live, page, msg, why: str) -> bool:
    live._out(refused(msg, why, page))
    return False


def power(live, msg: dict) -> None:
    """A power action (Session.power's rules). Anything but Enable ends what drove the machine whether or not the G474 took it (a Stop it
    refuses, a link that drops mid-command): the host holds where it is, never a mode still running toward a target."""
    action = msg.get("action")
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if live.crank is not None:  # the crank-level rig: its engine's own enable, release, stop (host/rigverbs.py power)
        with live.crank.lock:
            rigverbs.power(live.crank, action, msg.get("leg"), force=msg.get("force") is True)
        return
    try:
        live.session.power(action, force=msg.get("force") is True, leg=msg.get("leg"))
    finally:
        if action != "enable":
            live.hold()


def mode(live, name: str, msg: dict | None = None, page=None) -> None:
    """A mode (host/modegate.py says which may run): idle holds; move and script hold with their label (Go and Run need no mode
    switch: modeless, 04 P1.4); balance is a real trial (host/realmodes.py start: its secs, scale and record); the rest is refused with what it misses."""
    if name in realmodes.TRIAL_MODES:
        realmodes.start(live, page, msg or {"mode": name})
        return
    if why := modegate.refusal(modegate.report(live), name):
        raise ValueError(why)
    if name == "idle":
        live.session.set_mode("hold")
        live.hold()
    elif name in modegate.RUNS:
        live.session.require_on()
        live.hold(keep_label=True)
        live.session.mode = name
    else:
        raise ValueError(f"mode {name!r}: one of {list(modegate.MODES)}")


def shadow(live, msg: dict) -> None:
    """`shadow on|off` (12 §3.1, P2.4c): the shadow beside this machine; refused when the session has none (SP2_SHADOW=0)."""
    action = msg.get("action")
    if action not in ("on", "off"):
        raise ValueError(f"shadow: action on or off, not {action!r}")
    feed = getattr(live, "shadow", None)
    if feed is None:
        raise ValueError("shadow disabled: SP2_SHADOW=0")
    feed.set(action == "on")


def run(live, page, msg: dict) -> None:
    """One admitted command, on a command thread; ValueError / LinkError: refused, nothing changed. The lease is looked at again here:
    the page that sent it may have left, or been taken over, while it waited behind a slow one."""
    kind = msg["type"]
    if not leads(live, msg, page):
        raise ValueError(f"{kind}: page #{page} no longer leads (the lease is {live.lease.holder})")
    if kind == "power" and msg.get("action") == "recover":  # the crank-level rig's ladder (host/recover.py), a power verb
        if live.crank is None:
            raise ValueError("power recover: this machine is not a crank-level rig")
        with live.crank.lock:
            live.crank.note = rigverbs.run(live.crank, "recover", msg)
    elif kind == "power":
        power(live, msg)
    elif kind == "mode":
        mode(live, str(msg.get("mode")), msg, page)
    elif kind == "ladder":
        live._out({"type": "ladder", "to": page, "ok": True, "data": realmodes.ladder_status(live)})
    elif kind == "readiness":
        live._out({"type": "readiness", "to": page, **modegate.report(live)})
    elif kind == "script" and live.crank is not None:  # the crank-level rig's run (host/rigverbs.py script / script_action)
        if msg.get("record") is not None:
            raise ValueError("script: record is the platform's; the crank-level rig's runs are filed by the engine (runs_dir)")
        with live.crank.lock:
            if msg.get("action") in ("pause", "resume"):
                live.crank.note = rigverbs.script_action(live.crank, msg.get("action"))
            else:
                live.crank.note = rigverbs.script(live.crank, msg)
    elif kind == "script" and msg.get("action") in ("pause", "resume"):  # the platform's run: its one clock (host/scripts.py Progress)
        with live.session.runner.lock:
            script_run = live.session.host.mode
            if not isinstance(script_run, ScriptRun):
                raise ValueError("script pause: no script is running")
            script_run.progress.want = msg["action"] == "resume"
    elif kind == "script" and msg.get("record") is not None:
        record(live, page, msg)
    elif kind == "script":
        realscripts.start(live, page, msg.get("name"), msg)
    elif kind == "move" and live.crank is not None:  # the crank-level rig: its move (host/rigverbs.py move)
        with live.crank.lock:
            live.crank.note = rigverbs.move(live.crank, msg)
    elif kind == "move":
        realmove.start(live, page, msg)
    elif kind == "stream" and live.crank is not None:  # the crank-level rig's stream (host/rigverbs.py stream)
        with live.crank.lock:
            live.crank.note = rigverbs.stream(live.crank, msg)
    elif kind == "stream":
        raise ValueError("stream: the platform's stream is not on the real machine yet (the sim's is)")
    elif kind == "stopScript" and live.crank is not None:
        with live.crank.lock:
            live.crank.script_stop("the script was stopped")
    elif kind == "stopScript":
        realscripts.stop(live)
    elif kind == "fw":
        fw_log(live, page, msg)
    elif kind == "cal" or kind == "calrun":  # the calibration verbs (12 §3.5; host/calverbs.py)
        calverbs.run(live, page, msg)
    elif kind == "calrun":
        calrun(live, msg)
    elif kind == "shadow":
        shadow(live, msg)
    else:
        raise ValueError(f"{kind}: not on the real machine yet")


def fw_log(live, page, msg: dict) -> None:
    """fw.log: the console text of the G474, read with the reader held and the drives off (RealMachine.diag). Refused with its code
    (streaming, no_link, busy) as a ValueError, which the page gets as a refusal."""
    try:
        got = live.session.machine.diag(float(msg.get("wait", 1.0)))
    except realmachine.DiagRefused as e:
        raise ValueError(str(e)) from e
    live._out({"type": "fw", "to": page, **got})


def calrun(live, msg: dict) -> None:
    """A calibration verb that acts on the running machine (host/calverbs.py); crank-level only in P1.7."""
    if live.crank is None:
        raise ValueError("calrun: this machine is not a crank-level rig")
    eng, action = live.crank, msg.get("action")
    with live.crank.lock:
        if action == "trim":
            out = calverbs.trim(eng, int(msg["leg"]), float(msg["deg"]))
        elif action == "current":
            out = calverbs.current(eng, [float(x) for x in (msg["ma"] if isinstance(msg["ma"], list) else [msg["ma"]] * 6)])
        elif action == "zero.apply":
            if msg.get("source") != "manual":
                raise ValueError(f"zero.apply: source {msg.get('source')!r}: manual only (P1.7)")
            out = calverbs.zero_apply(eng, rigverbs.legs_of(msg["legs"]), msg.get("truth_deg"), int(msg["expect_rev"]), msg.get("keep_fraction") is True)
        else:
            raise ValueError(f"calrun: no action {action!r}")
        eng.note = out


def record(live, page, msg: dict) -> None:
    """A script with `record` (a slug, or "" for a stamped name): run `msg.name` and record it as <runs_dir>/<record>.json (host.paths)
    (host/realrecord.py); refused before anything starts if either fails. ({type: record} is gone: 00-R3.)"""
    name = msg.get("name")
    if name not in realscripts.KNOWN:
        raise ValueError(f"script {name!r}: one of {list(realscripts.KNOWN)}")
    meta = {"script": name, "params": realscripts.params_for(name, msg), "machine": str(live.spec)}
    label = f"{live.spec} machine: {realscripts.build(meta['params']).label}"  # (the run's own numbers, not the registry's defaults)
    rec = realrecord.Recording(msg.get("record") or realrecord.stamp_name(str(live.spec), name), label, meta)
    realscripts.start(live, page, name, msg, rec)
