"""host/contract/verbs.py + host/contract/verbtable.py: one table derives the policies, KINDS, TAKEN and hello.verbs."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from host.contract import verbs, verbtable

ROOT = Path(__file__).resolve().parents[1]
STOP, REL, SS = ("power", "stop"), ("power", "release"), ("stopScript", None)

# host/session/policy.py before the table (3ba6e417 :20-36, :44-50), literally; less ("sim", "undisturb"), deleted 12-07 with the Disturb card's End loads (nothing a hand does outlasts it)
OLD_SIM = dict(
    urgent={STOP, REL},
    coalesced={"stream", "ranges"},
    drives={"mode", "stream", "move", "script", "power"},
    free={STOP, REL, SS, ("ranges", None), ("sim", "preview")},
    pausing={("sim", "pause")},
    with_action={"power", "sim"},
    refusal_action={"sim"},
)
OLD_REAL = dict(OLD_SIM, drives=OLD_SIM["drives"] | {"record"}, free={STOP}, pausing=set(), refusal_action=set())
OLD_TAKEN = {("sim", "timescale"), ("sim", "preview"), STOP, REL, SS}
OLD_KINDS = {
    "mode",
    "stream",
    "move",
    "script",
    "stopScript",
    "ranges",
    "return",
    "rally",
    "power",
    "sim",
    "claim",
    "record",
}
# every difference is on purpose. (field, kind) -> (added, removed)
TAKE = (
    "claim",
    "take",
)  # a person's takeover, every connection may send it (gui_only decides, host/session/leasing.py)
READY = ("readiness", "get")  # every page's, paused too
VISION, VISION_LIVE, VISION_MEASURE = (
    ("cal", "vision"),
    ("cal", "vision.live"),
    ("cal", "vision.measure"),
)  # 11-30: the machines', free (host/camera/visioncal.py)
JOB_STOP = (
    "calrun",
    "job.stop",
)  # 12-02: a Stop of the calibration job or the lens record, every page's (host/calrun/caljobs.py stop)
REC = (
    ("rec", "start"),
    ("rec", "end"),
    ("runs", "list"),
)  # 12-02: the session recording and the runs' list, every page's (passive: they tap or read, move nothing: host/served/realsessionrec.py, host/served/realruns.py)
ROUTINES_FREE = (
    ("routines", "compile"),
    ("routines", "get"),
    ("routines", "list"),
    ("routines", "save"),
    ("routines", "delete"),
    ("runs", "delete"),
)  # 12-06/07: the routines page's compile (answered later, to its page), reads, save and delete, and the runs' delete: free (data only: no lease, no power state; `data` rows)
HOLD = (
    ("hold", None),
    ("hold", "renew"),
    ("hold", "release"),
)  # 12-13: the hold on the bench (host/session/holding.py): free, a claim of its own
VISION_STILL = (
    "cal",
    "vision.still",
)  # 12-01: one raw still for the geometric identification (free: it reads the camera and the encoders)
DELIBERATE = {
    ("free", "real"): (
        {
            SS,
            TAKE,
            READY,
            ("ranges", None),
            ("cal", "status"),
            ("cal", "history"),
            ("cal", "diff"),
            ("cal", "job"),
            ("cal", "next"),
            ("cal", "wiring"),
            ("ladder", "status"),
            ("esp", "lines"),  # the ESP's lines a G474 already passed up: a read (host/machine/realesp.py)
            (
                "sense",
                None,
            ),  # the plate IMU, the ball and the camera's health: a read at any time (host/served/realsense.py)
            ("fan", "get"),  # the fan's state as the G474 answers it: a read (host/machine/fan.py)
            ("light", "get"),  # the lamp's level as the G474 answers it: a read (host/machine/light.py)
            VISION,
            VISION_LIVE,
            VISION_MEASURE,
            VISION_STILL,
            JOB_STOP,
            *REC,
            *ROUTINES_FREE,
            *HOLD,
        },
        set(),
    ),  # the cal reads: free; ladder.status; ranges: every kind's (11-30, host/served/realwall.py); vision (11-30)
    ("drives", "real"): (
        {"calrun", "target", "park", "link", "camd"},
        {"record"},
    ),  # stream is every kind's; {type: record} is gone (script's record); calrun: writes drive; target: moves Balance's rest point (12-07); park (12-12); link: the TARGET fault (#1118); camd: control under the lease (#1212)
    ("with_action", "real"): (
        {
            "claim",
            "readiness",
            "script",
            "calrun",
            "fw",
            "esp",
            "fan",
            "light",
            "cal",
            "ladder",
            "rec",
            "runs",
            "routines",
            "hold",
            "link",
            "camd",
        },
        {"sim"},
    ),  # legs.* is gone: script.pause/resume, calrun: the crank-level rows; fw: the console; esp: the ESP32-C3; ladder; camd (#1212)
}


def _diff(field: str, kind: str, old: dict) -> tuple[set, set]:
    new = set(getattr(verbs.policy_for(kind), field))
    return new - set(old[field]), set(old[field]) - new


def test_derived_policy_equals_previous_except_listed():
    for field in OLD_REAL:
        assert _diff(field, "real", OLD_REAL) == DELIBERATE.get((field, "real"), (set(), set())), field
    emu, real = (
        verbs.policy_for("emu"),
        verbs.policy_for("real"),
    )  # the emulator's: the real machine's and its world (host/emu/emutime.py, emuworld.py)
    assert emu.pausing == {("sim", "pause")} and not real.pausing and emu.with_action - real.with_action == {"sim"}
    assert emu.free - real.free == {("sim", "preview")} and real.free <= emu.free
    assert (emu.urgent, emu.coalesced, emu.drives) == (real.urgent, real.coalesced, real.drives)
    assert (
        verbs.taken("emu") - OLD_TAKEN
        == {
            *HOLD,
            ("claim", None),
            READY,
            ("ladder", "status"),
            ("calrun", "job.stop"),
            ("cal", "status"),
            ("cal", "history"),
            ("cal", "diff"),
            ("cal", "vision"),
            ("rec", "end"),
            ("runs", "list"),
            ("runs", "delete"),
            ("routines", "get"),
            ("routines", "compile"),
            ("routines", "list"),
            ("routines", "save"),
            ("routines", "delete"),
            ("sense", None),
        }
        and OLD_TAKEN <= verbs.taken("emu")
    )  # claim: no simulated time; the ladder read; job.stop: a stop takes a paused simulation; the cal reads: files and a snapshot, no sim time (review 12-02; rec.stop: ending a recording needs no sim time)
    assert (
        verbs.message_types()
        == OLD_KINDS - {"record", "rally", "return"}
        | {
            "readiness",
            "calrun",
            "fw",
            "cal",
            "ladder",
            "rec",
            "runs",
            "routines",
            "link",
            "esp",
            "fan",
            "light",
            "target",
            "park",
            "hold",
            "sense",
            "camd",
        }
    )  # (no legs type; no rally or return type; target: Balance's rest point, 12-07; camd: control through the hub, #1212)


def test_rows_unique_and_type_level_flags_are_uniform():
    rows = verbs.rows()
    assert len({v.key for v in rows}) == len(rows)
    for t in {v.type for v in rows}:
        assert len({(v.drives, v.coalesced) for v in rows if v.type == t}) == 1, t
    assert all(v.lease in ("free", "lease") for v in rows)
    assert all(
        t in verbs.ARG_TYPES for v in rows for a in v.args for t in a.type.split("|")
    )  # a rig-typed argument names each of its types


def test_every_verb_has_a_handler_on_its_kind():
    """The registry is the dispatch (host/served/realcmd.py REAL_HANDLERS, one table for emu and real): every row on a kind has one, and
    every handler names a verb (tests/test_handler_registry.py checks the handlers themselves)."""
    from host.served import realcmd

    acted = {
        "claim",
        "claim.take",
        "sim.pause",
        "hold",
        "hold.renew",
        "hold.release",
    }  # acted on at admission (the lease, the hold; a pause): no handler
    table, kinds = realcmd.REAL_HANDLERS, ("emu", "real")
    for kind in kinds:
        names = {v.name for v in verbs.on(kind)}
        missing = {n for n in names if n not in table and n.split(".")[0] not in table} - acted
        assert not missing, (kind, missing)
    names = {v.name for k in kinds for v in verbs.on(k)} | {v.type for k in kinds for v in verbs.on(k)}
    assert set(table) <= names, set(table) - names


def test_allowed_names_where_a_verb_is():
    pause = verbs.find({"type": "sim", "action": "pause", "on": True})
    assert pause is not None and verbs.allowed(pause, "real", "platform").startswith("not_on_kind")  # pyright: ignore[reportOptionalMemberAccess]  # allowed() is None for an allowed verb; the assertion wants the refusal text, so None fails here
    assert verbs.allowed(pause, "emu", "platform") is None
    stream = verbs.find({"type": "stream", "target": [0] * 6})
    assert (
        verbs.allowed(stream, "real") is None and verbs.allowed(stream, "emu", "crank-level") is None
    )  # every kind, both rigs
    assert verbs.find({"type": "power", "action": "jump"}) is None and verbs.allowed(None, "real") is None
    assert verbs.find({"type": "move", "action": "x"}) is verbs.find(
        {"type": "move"}
    )  # (no action in a type without one)


def test_hello_verbs_filtered_by_kind_and_rig():
    emu = {(v["type"], v["action"]) for v in verbs.hello_verbs("emu")}
    real = {(v["type"], v["action"]) for v in verbs.hello_verbs("real")}
    assert ("stream", None) in emu and ("stream", None) in real  # stream is every kind's
    assert ("sim", "pause") in emu and ("sim", "pause") not in real  # the simulated world: the emulator's alone
    crank = verbs.hello_verbs("real", "crank-level")
    assert [v for v in crank if v["type"] == "move"] and not [
        v for v in crank if v["type"] == "mode"
    ]  # move is on both rigs
    rel = next(v for v in verbs.hello_verbs("real") if v["action"] == "release")
    assert (
        not rel.get("args") and "guiOnly" not in rel
    )  # (no forced release: a release has no pose guard to force, 12-01)


def test_verbs_imports_nothing_heavy():
    code = (
        "import sys; sys.path.insert(0, %r)\nimport host.contract.verbs, host.contract.verbtable\nhost.contract.verbs.rows()\n"
        "a = sorted(m for m in ('mujoco', 'coal', 'numpy') if m in sys.modules)\nimport host.safety.powerrules\n"
        "print(a, sorted(m for m in ('mujoco', 'coal') if m in sys.modules))"
    ) % str(ROOT)
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[] []", r.stdout  # (powerrules reads wiremsg, which has numpy: no simulator)


def test_real_dispatch_has_no_shadowed_branch():
    """realcmd dispatches by the verb registry (realcmd.REAL_HANDLERS): one handler per row name, so no branch can shadow another (its
    old `calrun` branch and function were, behind `cal or calrun`). Every calrun action resolves to host/calrun/calhandlers.py's own handler."""
    from host.calrun import calhandlers
    from host.served import realcmd
    from host.contract import verbs

    assert not hasattr(realcmd, "calrun")
    for action in ("trim", "current", "zero.apply", "restore"):
        name = f"calrun.{action}"
        got = verbs.handler_for(realcmd.REAL_HANDLERS, {"type": "calrun", "action": action})
        assert got is calhandlers.REAL[name], name


def test_balance_trial_seconds_are_published_by_the_mode_row_and_inside_the_host_bound():
    """Bug (a): the page's Balance press sends mode balance with no secs, and the host refuses it (realmodes.parse needs 0 < secs <= the
    trial bound). The mode row declares the bound and the trial's default for balance only (hello.verbs valueDefaults: the page fills it,
    any other mode is sent as it was), and the default is a message the host takes."""
    from host.served import realmodes
    from host.safety.ladder import S1_MIN_SECS

    row = verbs.find({"type": "mode", "mode": "balance"})
    assert row is not None
    pub = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "platform")}[("mode", None)]
    assert pub["valueDefaults"] == {"mode": {"balance": {"secs": 20.0}}}
    assert "secs" not in pub.get(
        "bounds", {}
    )  # the (0, TRIAL_MAX_S] bound is realmodes.parse's alone (an inclusive row bound cannot say it)
    assert "defaults" not in pub  # a value default is per mode: the stream mode's message does not carry it
    assert verbtable.BALANCE_MIN_S == S1_MIN_SECS  # the help says how short a trial can still pass
    assert verbtable.BALANCE_TRIAL_S >= S1_MIN_SECS  # the default trial is one S1 can judge
    assert realmodes.parse({"mode": "balance", "secs": 20.0}).secs == 20.0


@pytest.mark.parametrize("mode", ["balance", "stream"])
@pytest.mark.parametrize(
    "secs, ok", [(0.5, True), (120.0, True), (0.0, False), (-1.0, False), (120.5, False), (float("nan"), False)]
)
def test_the_host_alone_bounds_secs_to_a_trial_for_every_mode(mode, secs, ok):
    """Pins the bound's one owner: a (0, TRIAL_MAX_S] trial, on balance and on stream, from realmodes.parse (the page sends what it is given)."""
    from host.served import realmodes

    if ok:
        assert realmodes.parse({"mode": mode, "secs": secs}).secs == secs
    else:
        with pytest.raises(ValueError, match="secs"):
            realmodes.parse({"mode": mode, "secs": secs})


def test_the_balance_message_the_row_fills_plans_on_the_real_machine():
    """The page's Balance press: its message, with the row's value default filled (hello valueDefaults), goes through realmodes.plan at a
    machine that passes the gate: the host starts the S1 trial (before the fix the host refused it: 'secs None')."""
    from host.served import realmodes
    from host.session import modegate

    ready = modegate.Snapshot(kind="real", power="on", tilt_cap=2.4, planner=True, stage_max="S1", sig="abc")
    msg = json.loads(
        (ROOT / "tests" / "fixtures" / "balance_press.json").read_text()
    )  # the page's message (control_balance_press.test.mjs pins it)
    p = realmodes.plan(ready, msg)
    assert (p.stage, p.request.secs) == ("S1", 20.0)


def test_the_cli_fills_the_balance_trial_the_page_fills_and_leaves_other_modes_alone():
    """One source for the default: `mode balance` without --secs sends the row's trial seconds, as the page's Balance press does; a
    stream mode's message is left as it is."""
    assert verbs.with_value_defaults(
        verbs.find({"type": "mode", "mode": "balance"}), {"type": "mode", "mode": "balance"}
    ) == {
        "type": "mode",
        "mode": "balance",
        "secs": verbtable.BALANCE_TRIAL_S,
    }
    assert verbs.with_value_defaults(
        verbs.find({"type": "mode", "mode": "stream"}), {"type": "mode", "mode": "stream"}
    ) == {"type": "mode", "mode": "stream"}
    assert (
        verbs.with_value_defaults(
            verbs.find({"type": "mode", "mode": "balance"}), {"type": "mode", "mode": "balance", "secs": 5.0}
        )["secs"]
        == 5.0
    )


def test_the_cli_message_fills_the_balance_trial_and_leaves_a_stream_message_alone():
    """Through the CLI's own parser (cli.message → with_value_defaults): `mode balance` without --secs carries the row's trial seconds, as
    the page's Balance press does; `mode stream` is sent as it is."""
    from host.client import cli

    ap = cli.parser()
    assert cli.message(ap.parse_args(["mode", "balance"])) == {
        "type": "mode",
        "mode": "balance",
        "secs": verbtable.BALANCE_TRIAL_S,
    }
    assert cli.message(ap.parse_args(["mode", "stream"])) == {"type": "mode", "mode": "stream"}
