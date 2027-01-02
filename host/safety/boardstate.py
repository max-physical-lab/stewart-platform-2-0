"""The board's state: one word for where the whole machine stands, from the host down to the platform.

The states are mutually exclusive and checked in layer order (the first that holds is the state): a lower layer means nothing while
a higher one is down (no drive state without a link, no position without the drives' reads). STATES is the one table of what each
means (host/client/digest.py says it to an agent; what to run is host/safety/powersteps.py next_steps); `classify` is the one rule (frame.board).

    layer       state           holds when
    host        host_dead       the host's tick (or its legs loop) died
    connection  no_board        no USB device with the G474's serial is plugged in
                port_held       another process holds the port (or the calibration's lock stayed taken)
                refused         the host refuses this machine (calibration gate, firmware identity)
                restarting      the hub opens its machine again on purpose (an emulator restarted)
                no_answer       the port opened but the G474 gave no status
                link_down       a session's link went silent (its own reconnect goes on)
    drives      no_motor_power  the G474 answers but no leg gives an encoder read (the motor supply is off, or no drive answers)
                legs_unread     the G474 answers but some legs give no encoder read (those drives), or none does and some drives answer
                                (the legs named are the ones whose drive does not)
    board       booting         the firmware configures the drives and finds each crank
                fault           the firmware's fault (a drive tripped or went silent): the other legs hold
                enabling        the drives come on where they stand, then every leg goes a little out and back to show that its motor follows
                clearing        a tripped drive re-enables itself
    position    pose_unknown    the encoders' angles fit no platform pose (a folded leg too)
                position_lost   legs lost their position after a reset (STATUS.qok)
                rotation_alarm  the plate turned and the cranks did not (host/safety/lastpose.py): motion is refused until it is dismissed or calibrated
                turn_doubt      a leg may be a whole turn off (host/safety/lastpose.py): motion is refused, Enable is not
                cal_pending     a calibration write's outcome is unknown: Enable is held
    ready       off             drives off, every check passed: Enable may be pressed
                tripped         a runtime guard stopped the drives (hwc/serve/machine/runner.py on_telemetry): braked and holding, the hub serves on
                stopped         braked and holding (F7)
                on              enabled, holding where it stands, no mode drives it
                running         enabled, a mode drives it (stream, move, script, balance)

Pure: no I/O; the frames (host/served/realframe.py) gather the Facts."""

from __future__ import annotations

from dataclasses import dataclass

from host.base.machines import QOK_ALL
from host.safety.powerrules import held_code  # (the hold's code: its prefix, one rule)

# state -> {layer, means}
STATES: dict[str, dict[str, str]] = {
    "host_dead": {
        "layer": "host",
        "means": "the host's control tick (or its legs loop) died: nothing is commanded",
    },
    "no_board": {
        "layer": "connection",
        "means": "no USB device with the G474's serial is plugged in",
    },
    "port_held": {
        "layer": "connection",
        "means": "another process holds the G474's port, or the calibration is being written",
    },
    "refused": {
        "layer": "connection",
        "means": "the host refuses to drive this machine (its calibration gate or firmware identity)",
    },
    "restarting": {
        "layer": "connection",
        "means": "the hub opens its machine again on purpose",
    },
    "no_answer": {
        "layer": "connection",
        "means": "the port opened but the G474 sends no status",
    },
    "link_down": {
        "layer": "connection",
        "means": "the G474 stopped answering; the host reconnects by itself, the firmware holds the drives",
    },
    "no_motor_power": {
        "layer": "drives",
        "means": "the G474 answers but no leg gives an encoder read",
    },
    "legs_unread": {
        "layer": "drives",
        "means": "the G474 answers but some legs give no encoder read",
    },
    "booting": {
        "layer": "board",
        "means": "the firmware configures the drives and finds where each crank lies",
    },
    "fault": {
        "layer": "board",
        "means": "the firmware stopped on a fault (a drive tripped, went silent or did not follow); the other legs hold. A leg that again does not follow after an Enable: see that nothing holds the plate, then Release, then Enable; if that does not help either: look at its motor, drive and cable",
    },
    "enabling": {
        "layer": "board",
        "means": "the drives come on where they stand, then the plate moves about 3 mm out and back: each leg shows that its motor follows (a crank loose behind its motor is not seen by this)",
    },
    "clearing": {
        "layer": "board",
        "means": "a tripped drive re-enables itself",
    },
    "pose_unknown": {
        "layer": "position",
        "means": "the encoders' crank angles fit no platform pose: the host holds and refuses Enable",
    },
    "position_lost": {
        "layer": "position",
        "means": "legs lost their position after a reset (STATUS.qok)",
    },
    "turn_doubt": {
        "layer": "position",
        "means": "a leg may be a whole turn (22.5° of crank) off: motion is refused, Enable is not",
    },
    "rotation_alarm": {
        "layer": "position",
        "means": "the plate IMU turned and the cranks did not: the whole machine was turned, or a crank slipped: motion is refused, Enable is not",
    },
    "cal_pending": {
        "layer": "position",
        "means": "a calibration write's outcome is unknown: Enable is held",
    },
    "off": {
        "layer": "ready",
        "means": "the drives are off and every check passes: Enable may be pressed",
    },
    "tripped": {
        "layer": "ready",
        "means": "a runtime guard (the acceleration cap or the jump check) stopped the drives: braked and holding; the hub serves on",
    },
    "stopped": {
        "layer": "ready",
        "means": "braked and holding (F7)",
    },
    "on": {
        "layer": "ready",
        "means": "enabled, holding where it stands; no mode drives it",
    },
    "running": {"layer": "ready", "means": "enabled, a mode drives it"},
}
LAYERS = ("host", "connection", "drives", "board", "position", "ready")
_ABSENT = {
    "no_board": "no_board",
    "port_held": "port_held",
    "refused": "refused",
    "restarting": "restarting",
    "no_answer": "no_answer",
}


@dataclass(frozen=True)
class Facts:
    """What the state is judged from (the frames gather it; host/served/realframe.py)."""

    absent: str | None = None  # why no session is open (host/machine/absent.py CAUSES); None: one is
    absent_why: str | None = None  # its words (the open's failure)
    unread: tuple[int, ...] = ()  # the legs with no encoder read (an open session's STATUS: a leg's q or t not finite)
    host_dead: str | None = None
    link_lost: str | None = None  # an open session's link is down (RtMachine.lost)
    state: str = "off"  # the firmware's power state (STATUS)
    fault: str | None = None
    pose_lost: str | None = None  # Host.lost
    qok: int = QOK_ALL
    held: str | None = None  # the machine's Enable hold (`turn_doubt: …` or `cal_pending: …`)
    mode: str = "idle"  # the host's mode
    tripped: str | None = (
        None  # the runner's last guard trip, until the drives are on again (hwc/serve/machine/runner.py on_telemetry)
    )
    back: tuple[int, ...] = ()  # the legs with no crank angle whose drive answers the heartbeat (STATUS.back)
    motor: str | None = (
        None  # the G474's motor supply switch as its last HEALTH said: 'on' / 'off' (None: no switch to tell, e.g. an older firmware)
    )


Board = dict[str, str | list[int] | None]  # frame.board: {state, why, legs}


def _out(state: str, why: str | None = None, legs: tuple[int, ...] | list[int] = ()) -> Board:
    return {"state": state, "why": why, "legs": list(legs)}


def classify(f: Facts) -> Board:
    """frame.board: {state, why, legs}: the state (STATES), its words from the machine (None: the table's say it), the legs it names."""
    if f.host_dead:
        return _out("host_dead", f.host_dead)
    if f.absent is not None:
        return _absent(f)
    if f.link_lost:
        return _out("link_down", f.link_lost)
    if (
        f.unread and f.state != "booting"
    ):  # (booting: no reads yet, by design) the drives' layer comes before the firmware's word for it
        return _drives(f)
    return _firmware(f) or _position(f) or _ready(f)


MOTOR_OFF_WHY = "the host switched the motor power off (power motor on brings it back)"  # the switch said off: not a supply that is missing
BOOTED_WHY = "every drive answers and none has a crank angle yet"
NO_SUPPLY_WHY = "no supply seen: the motor power is on and no drive answers"  # the switch said on: the supply or the drives are not there


def _drives(f: Facts) -> Board:
    if len(f.unread) < 6:
        return _out("legs_unread", f.fault, f.unread)
    if f.motor == "off":
        return _out("no_motor_power", MOTOR_OFF_WHY, f.unread)
    silent = [leg for leg in f.unread if leg not in f.back]
    if f.back and silent:  # some drives answer, so the supply is there: the silent ones are what is wrong
        why = f"no answer from the drive of legs {silent}; those of legs {list(f.back)} answer, with no crank angle yet"
        return _out("legs_unread", why, silent)
    if f.back:
        return _out("no_motor_power", BOOTED_WHY, f.unread)
    return _out("no_motor_power", NO_SUPPLY_WHY if f.motor == "on" else f.fault, f.unread)


def _absent(f: Facts) -> Board:
    """No session open: why (host/machine/absent.py CAUSES)."""
    return _out(_ABSENT.get(f.absent or "", "refused"), f.absent_why)


def _firmware(f: Facts) -> Board | None:
    if f.state in ("booting", "enabling", "clearing"):
        return _out(f.state)
    if f.state == "fault":
        return _out("fault", f.fault)
    return None


def _position(f: Facts) -> Board | None:
    if f.pose_lost:
        return _out("pose_unknown", f.pose_lost)
    if f.qok != QOK_ALL:
        return _out("position_lost", None, [i for i in range(6) if not f.qok >> i & 1])
    if f.held and f.state != "on":
        return _out(held_code(f.held), f.held)
    return None


def _ready(f: Facts) -> Board:
    if f.tripped and f.state != "on":
        return _out("tripped", f.tripped)
    if f.state == "on":
        return _out("on") if f.mode == "idle" else _out("running", f.mode)
    if f.state in ("off", "stopped"):
        return _out(f.state)
    return _out("fault", f"unknown firmware state {f.state!r}")
