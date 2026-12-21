"""The board's state: one word for where the whole machine stands, from the host down to the platform, so a page says it one way.

The states are mutually exclusive and checked in layer order (the first that holds is the state): a lower layer means nothing while
a higher one is down (no drive state without a link, no position without the drives' reads). STATES is the one table of what each
means and what to do (hello.boardStates); `classify` is the one rule (frame.board). The monitor page and the
playground read both; neither derives a state of its own.

    layer       state           holds when
    host        host_dead       the host's tick (or its legs loop) died
    connection  no_board        no USB device with the G474's serial is plugged in
                port_held       another process holds the port (or the calibration's lock stayed taken)
                refused         the host refuses this machine (calibration gate, firmware identity)
                restarting      the hub opens its machine again on purpose (an emulator restarted)
                no_answer       the port opened but the G474 gave no status
                link_down       a session's link went silent (its own reconnect goes on)
    drives      no_motor_power  the G474 answers but no leg gives an encoder read (the motor supply is off, or no drive answers)
                legs_unread     the G474 answers but some legs give no encoder read (those drives)
    board       booting         the firmware configures the drives and finds each crank
                fault           the firmware's fault (a drive tripped or went silent): the other legs hold
                enabling        each drive is zeroed where it stands and enabled
                clearing        a tripped drive re-enables itself
    position    pose_unknown    the encoders' angles fit no platform pose (a folded leg too)
                position_lost   legs lost their position after a reset (STATUS.qok)
                turn_doubt      a leg may be a whole turn off (host/safety/lastpose.py): motion is refused, Enable is not
                cal_pending     a calibration write's outcome is unknown: Enable is held
    ready       off             drives off, every check passed: Enable may be pressed
                tripped         a runtime guard stopped the drives (host/served/rtrun.py on_telemetry): braked and holding, the hub serves on
                stopped         braked and holding (F7)
                on              enabled, holding where it stands, no mode drives it
                running         enabled, a mode drives it (stream, move, script, balance)

Pure: no I/O; the frames (host/served/realframe.py) gather the Facts."""

from __future__ import annotations

from dataclasses import dataclass

from host.base.fwcfg import QOK_ALL
from host.safety.powerrules import held_code  # (the hold's code: its prefix, one rule)

# state -> {layer, title, tone, means, next}: tone is the page's color (alarm, warn, down, cool, hot, fine, live)
STATES: dict[str, dict[str, str]] = {
    "host_dead": {
        "layer": "host",
        "title": "host died",
        "tone": "alarm",
        "means": "the host's control tick (or its legs loop) died: nothing is commanded",
        "next": "restart the server",
    },
    "no_board": {
        "layer": "connection",
        "title": "no board",
        "tone": "down",
        "means": "no USB device with the G474's serial is plugged in",
        "next": "plug the G474 in (the hub finds it by itself)",
    },
    "port_held": {
        "layer": "connection",
        "title": "port held",
        "tone": "warn",
        "means": "another process holds the G474's port, or the calibration is being written",
        "next": "end the other process; the hub retries",
    },
    "refused": {
        "layer": "connection",
        "title": "refused",
        "tone": "alarm",
        "means": "the host refuses to drive this machine (its calibration gate or firmware identity)",
        "next": "read why; fix it, the hub retries",
    },
    "restarting": {
        "layer": "connection",
        "title": "restarting",
        "tone": "cool",
        "means": "the hub opens its machine again on purpose",
        "next": "wait",
    },
    "no_answer": {
        "layer": "connection",
        "title": "no answer",
        "tone": "alarm",
        "means": "the port opened but the G474 sends no status",
        "next": "check the firmware runs (reset or reflash the G474)",
    },
    "link_down": {
        "layer": "connection",
        "title": "link down",
        "tone": "alarm",
        "means": "the G474 stopped answering; the host reconnects by itself, the firmware holds the drives",
        "next": "check the USB cable",
    },
    "no_motor_power": {
        "layer": "drives",
        "title": "no motor power",
        "tone": "warn",
        "means": "the G474 answers but no leg gives an encoder read",
        "next": "turn the motor supply on (power motor on: the G474 boots the drives again by itself, drivable in about three seconds)",
    },
    "legs_unread": {
        "layer": "drives",
        "title": "legs unread",
        "tone": "warn",
        "means": "the G474 answers but some legs give no encoder read",
        "next": "check those drives' CAN wiring and supply",
    },
    "booting": {
        "layer": "board",
        "title": "booting",
        "tone": "cool",
        "means": "the firmware configures the drives and finds where each crank lies",
        "next": "wait",
    },
    "fault": {
        "layer": "board",
        "title": "fault",
        "tone": "alarm",
        "means": "the firmware stopped on a fault (a drive tripped or went silent); the other legs hold",
        "next": "Clear the tripped legs, or Release then Enable",
    },
    "enabling": {
        "layer": "board",
        "title": "enabling",
        "tone": "hot",
        "means": "each drive is zeroed where it stands and enabled",
        "next": "wait",
    },
    "clearing": {
        "layer": "board",
        "title": "clearing",
        "tone": "hot",
        "means": "a tripped drive re-enables itself",
        "next": "wait",
    },
    "pose_unknown": {
        "layer": "position",
        "title": "pose unknown",
        "tone": "alarm",
        "means": "the encoders' crank angles fit no platform pose: the host holds and refuses Enable",
        "next": "find the folded or mislabelled leg",
    },
    "position_lost": {
        "layer": "position",
        "title": "position lost",
        "tone": "warn",
        "means": "legs lost their position after a reset (STATUS.qok)",
        "next": "Release, then power reboot each of those legs",
    },
    "turn_doubt": {
        "layer": "position",
        "title": "whole turn in doubt",
        "tone": "warn",
        "means": "a leg may be a whole turn (22.5° of crank) off: motion is refused, Enable is not",
        "next": "calibrate from the camera (cal vision-apply)",
    },
    "cal_pending": {
        "layer": "position",
        "title": "calibration pending",
        "tone": "warn",
        "means": "a calibration write's outcome is unknown: Enable is held",
        "next": "restart the server (its open reconciles it)",
    },
    "off": {
        "layer": "ready",
        "title": "off",
        "tone": "cool",
        "means": "the drives are off and every check passes: Enable may be pressed",
        "next": "Enable",
    },
    "tripped": {
        "layer": "ready",
        "title": "guard trip",
        "tone": "alarm",
        "means": "a runtime guard (the acceleration cap or the jump check) stopped the drives: braked and holding; the hub serves on",
        "next": "read why, then Enable resumes",
    },
    "stopped": {
        "layer": "ready",
        "title": "stopped",
        "tone": "hot",
        "means": "braked and holding (F7)",
        "next": "Enable resumes, Release lets it down",
    },
    "on": {
        "layer": "ready",
        "title": "on",
        "tone": "fine",
        "means": "enabled, holding where it stands; no mode drives it",
        "next": "pick a mode",
    },
    "running": {"layer": "ready", "title": "running", "tone": "live", "means": "enabled, a mode drives it", "next": ""},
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
    link_lost: str | None = None  # an open session's link is down (RealMachine.lost)
    state: str = "off"  # the firmware's power state (STATUS)
    fault: str | None = None
    pose_lost: str | None = None  # Host.lost
    qok: int = QOK_ALL
    held: str | None = None  # the machine's Enable hold (`turn_doubt: …` or `cal_pending: …`)
    mode: str = "idle"  # the host's mode
    tripped: str | None = (
        None  # the runner's last guard trip, until the drives are on again (host/served/rtrun.py on_telemetry)
    )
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
        return _drives(f.unread, f.fault, f.motor)
    return _firmware(f) or _position(f) or _ready(f)


MOTOR_OFF_WHY = "the host switched the motor power off (power motor on brings it back)"  # the switch said off: not a supply that is missing
NO_SUPPLY_WHY = "no supply seen: the motor power is on and no drive answers"  # the switch said on: the supply or the drives are not there


def _drives(unread: tuple[int, ...], why: str | None, motor: str | None = None) -> Board:
    state = "no_motor_power" if len(unread) == 6 or not unread else "legs_unread"
    if state == "no_motor_power" and motor in ("on", "off"):
        why = MOTOR_OFF_WHY if motor == "off" else NO_SUPPLY_WHY
    return _out(state, why, unread)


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
