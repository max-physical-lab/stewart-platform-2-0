"""host/verbs.py + host/verbtable.py: one table derives the policies, KINDS, TAKEN and hello.verbs (12-verb-catalog.md §6)."""

import subprocess
import sys
from pathlib import Path

from host import verbs

ROOT = Path(__file__).resolve().parents[1]
STOP, REL, SS = ("power", "stop"), ("power", "release"), ("stopScript", None)

# host/policy.py before the table (3ba6e417 :20-36, :44-50), literally
OLD_SIM = dict(urgent={STOP, REL}, coalesced={"stream", "ranges"}, drives={"mode", "stream", "move", "script", "power"},
               free={STOP, REL, SS, ("sim", "undisturb"), ("ranges", None), ("sim", "preview")}, pausing={("sim", "pause")},
               with_action={"power", "sim"}, refusal_action={"sim"})
OLD_REAL = dict(OLD_SIM, drives=OLD_SIM["drives"] | {"record"}, free={STOP}, pausing=set(), refusal_action=set())
OLD_TAKEN = {("sim", "timescale"), ("sim", "preview"), ("sim", "undisturb"), STOP, REL, SS}
OLD_KINDS = {"mode", "stream", "move", "script", "stopScript", "ranges", "return", "rally", "power", "sim", "claim", "record"}
# 04 §7.4: every difference is on purpose. (field, kind) -> (added, removed)
TAKE = ("claim", "take")  # P1.3b (U2): a person's takeover, every connection may send it (gui_only decides, host/leasing.py)
SHADOW_ON, SHADOW_OFF = ("shadow", "on"), ("shadow", "off")  # P2.4c: the shadow beside a real machine (12 §3.1), free, refused without SP2_SHADOW
READY = ("readiness", "get")  # P1.4: every page's, paused too
VISION, VISION_LIVE, VISION_MEASURE = ("cal", "vision"), ("cal", "vision.live"), ("cal", "vision.measure")  # 11-30: the machines', free (host/camera/visioncal.py)
VISION_TAU = ("cal", "vision.tau")  # 12-01: the camera's offset from the motion Live streamed (free: it reads the camera and the encoders)
DELIBERATE = {
    ("free", "real"): ({SS, TAKE, READY, ("ranges", None), ("cal", "status"), ("cal", "history"), ("cal", "diff"), ("cal", "job"), ("cal", "next"), SHADOW_ON, SHADOW_OFF, ("ladder", "status"), VISION, VISION_LIVE, VISION_MEASURE, VISION_TAU}, set()),  # the cal reads (P3.5a): free; ladder.status (P5.5); ranges: every kind's (11-30, host/served/realwall.py); vision (11-30)
    ("free", "sim"): ({TAKE, READY, ("cal", "status"), ("cal", "history"), ("cal", "diff"), ("cal", "job"), ("cal", "next")}, {REL}),  # Release is guarded on every kind: the holder's; the cal reads answer on the sim too (P3.5b)
    ("drives", "real"): ({"calrun"}, {"record"}),  # stream is every kind's (P1.14b2); {type: record} is gone (00-R3: script's record); calrun: writes drive (P3.5a)
    ("with_action", "sim"): ({"claim", "readiness", "cal", "script"}, set()),  # claim.take, readiness.get, cal (P3.5b); script.pause/resume (P1.14b2)
    ("with_action", "real"): ({"claim", "readiness", "script", "calrun", "fw", "cal", "shadow", "ladder"}, {"sim"}),  # legs.* is gone (P1.14b2): script.pause/resume, calrun: the crank-level rows (P1.7); fw: the console (P1.9b); shadow: P2.4c; ladder: P5.5
}


def _diff(field: str, kind: str, old: dict) -> tuple[set, set]:
    new = set(getattr(verbs.policy_for(kind), field))
    return new - set(old[field]), set(old[field]) - new


def test_derived_policy_equals_previous_except_listed():
    for kind, old in (("sim", OLD_SIM), ("real", OLD_REAL)):
        for field in old:
            assert _diff(field, kind, old) == DELIBERATE.get((field, kind), (set(), set())), (field, kind)
    emu, real = verbs.policy_for("emu"), verbs.policy_for("real")  # the emulator's: the real machine's and its world (host/emutime.py, emuworld.py)
    assert emu.pausing == {("sim", "pause")} and not real.pausing and emu.with_action - real.with_action == {"sim"}
    assert emu.free - real.free == {("sim", "undisturb"), ("sim", "preview")} and real.free <= emu.free  # (every page may end a disturbance, as on the SIM)
    assert (emu.urgent, emu.coalesced, emu.drives) == (real.urgent, real.coalesced, real.drives)
    assert verbs.taken("sim") - OLD_TAKEN == {("claim", None), READY} and OLD_TAKEN <= verbs.taken("sim")  # claim: D18 (no simulated time)
    assert verbs.message_types() == OLD_KINDS - {"record", "rally", "return"} | {"readiness", "calrun", "fw", "cal", "shadow", "ladder"}  # (no legs type: P1.14b2; prune B: no rally, return)


def test_rows_unique_and_type_level_flags_are_uniform():
    rows = verbs.rows()
    assert len({v.key for v in rows}) == len(rows)
    for t in {v.type for v in rows}:
        assert len({(v.drives, v.coalesced) for v in rows if v.type == t}) == 1, t
    assert all(v.lease in ("free", "lease") for v in rows)
    assert all(t in verbs.ARG_TYPES for v in rows for a in v.args for t in a.type.split("|"))  # a rig-typed argument names each of its types


def test_every_verb_has_a_handler_on_its_kind():
    """The registry is the dispatch (host/commands.py SIM_HANDLERS, host/served/realcmd.py REAL_HANDLERS): every row on a kind has one, and every
    handler names a verb (tests/test_handler_registry.py checks the handlers themselves)."""
    from host import commands
    from host.served import realcmd  # the two machines' registries
    acted = {"claim", "claim.take", "sim.pause"}  # acted on at admission (the lease; a simulated machine's pause): no handler
    for kinds, table in ((("sim",), commands.SIM_HANDLERS), (("emu", "real"), realcmd.REAL_HANDLERS)):  # (one table for emu and real)
        for kind in kinds:
            names = {v.name for v in verbs.on(kind)}
            missing = {n for n in names if n not in table and n.split(".")[0] not in table} - acted
            assert not missing, (kind, missing)
        names = {v.name for k in kinds for v in verbs.on(k)} | {v.type for k in kinds for v in verbs.on(k)}
        assert set(table) <= names, (kinds, set(table) - names)


def test_allowed_names_where_a_verb_is():
    reboot = verbs.find({"type": "power", "action": "reboot", "leg": 1})
    assert reboot is not None and verbs.allowed(reboot, "sim", "platform").startswith("not_on_kind")  # pyright: ignore[reportOptionalMemberAccess]
    assert verbs.allowed(reboot, "emu", "platform") is None
    stream = verbs.find({"type": "stream", "target": [0] * 6})
    assert verbs.allowed(stream, "real") is None and verbs.allowed(stream, "emu", "crank-level") is None  # every kind, both rigs (P1.14b2)
    assert verbs.find({"type": "power", "action": "jump"}) is None and verbs.allowed(None, "real") is None
    assert verbs.find({"type": "move", "action": "x"}) is verbs.find({"type": "move"})  # (no action in a type without one)


def test_hello_verbs_filtered_by_kind_and_rig():
    sim = {(v["type"], v["action"]) for v in verbs.hello_verbs("sim")}
    real = {(v["type"], v["action"]) for v in verbs.hello_verbs("real")}
    assert ("stream", None) in sim and ("stream", None) in real  # stream is every kind's (P1.14b2 step 4)
    assert ("power", "reboot") in real and ("power", "reboot") not in sim
    crank = verbs.hello_verbs("real", "crank-level")
    assert [v for v in crank if v["type"] == "move"] and not [v for v in crank if v["type"] == "mode"]  # move is on both rigs (12 §3.3)
    rel = next(v for v in verbs.hello_verbs("real") if v["action"] == "release")
    assert rel["args"] == {"force?": "bool", "hand_on_plate?": "bool"} and rel["guiOnly"] == ["force", "hand_on_plate"]


def test_verbs_imports_nothing_heavy():
    code = ("import sys; sys.path.insert(0, %r)\nimport host.verbs, host.verbtable\nhost.verbs.rows()\n"
            "a = sorted(m for m in ('mujoco', 'coal', 'numpy') if m in sys.modules)\nimport host.safety.powerrules\n"
            "print(a, sorted(m for m in ('mujoco', 'coal') if m in sys.modules))") % str(ROOT)
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[] []", r.stdout  # (powerrules reads wiremsg, which has numpy: no simulator)


def test_real_dispatch_has_no_shadowed_branch():
    """realcmd dispatches by the verb registry (realcmd.REAL_HANDLERS): one handler per row name, so no branch can shadow another (its
    old `calrun` branch and function were, behind `cal or calrun`). Every calrun action resolves to host/cal/calhandlers.py's own handler."""
    from host.cal import calhandlers
    from host.served import realcmd
    from host import verbs

    assert not hasattr(realcmd, "calrun")
    for action in ("trim", "current", "zero.apply", "restore"):
        name = f"calrun.{action}"
        got = verbs.handler_for(realcmd.REAL_HANDLERS, {"type": "calrun", "action": action})
        assert got is calhandlers.REAL[name], name
