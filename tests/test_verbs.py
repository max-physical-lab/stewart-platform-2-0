"""host/verbs.py + host/verbtable.py: one table derives the policies, KINDS, TAKEN and hello.verbs (12-verb-catalog.md §6)."""

import ast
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
VISION, VISION_LIVE, VISION_MEASURE = ("cal", "vision"), ("cal", "vision.live"), ("cal", "vision.measure")  # 11-30: the machines', free (host/visioncal.py)
DELIBERATE = {
    ("free", "real"): ({SS, TAKE, READY, ("ranges", None), ("cal", "status"), ("cal", "history"), ("cal", "diff"), ("cal", "job"), ("cal", "next"), SHADOW_ON, SHADOW_OFF, ("ladder", "status"), VISION, VISION_LIVE, VISION_MEASURE}, set()),  # the cal reads (P3.5a): free; ladder.status (P5.5); ranges: every kind's (11-30, host/realwall.py); vision (11-30)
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
    assert verbs.policy_for("emu") == verbs.policy_for("real")
    assert verbs.taken("sim") - OLD_TAKEN == {("claim", None), READY} and OLD_TAKEN <= verbs.taken("sim")  # claim: D18 (no simulated time)
    assert verbs.message_types() == OLD_KINDS - {"record", "rally", "return"} | {"readiness", "calrun", "fw", "cal", "shadow", "ladder"}  # (no legs type: P1.14b2; prune B: no rally, return)


def test_rows_unique_and_type_level_flags_are_uniform():
    rows = verbs.rows()
    assert len({v.key for v in rows}) == len(rows)
    for t in {v.type for v in rows}:
        assert len({(v.drives, v.coalesced) for v in rows if v.type == t}) == 1, t
    assert all(v.lease in ("free", "lease") for v in rows)
    assert all(t in verbs.ARG_TYPES for v in rows for a in v.args for t in a.type.split("|"))  # a rig-typed argument names each of its types


def _compared(path: str, fn: str, name: str = "kind") -> set[str]:
    tree = ast.parse((ROOT / path).read_text())
    f = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
    return {c.value for node in ast.walk(f) if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == name
            for c in node.comparators if isinstance(c, ast.Constant) and isinstance(c.value, str)}


def test_every_dispatched_kind_is_a_verb_and_back():
    sim, real = _compared("host/commands.py", "apply"), _compared("host/realcmd.py", "run") | _compared("host/realcmd.py", "admit")
    assert sim and real
    types = verbs.message_types()
    assert sim <= types and real <= types, (sim - types, real - types)
    assert types <= sim | real, f"a verb nobody dispatches: {types - sim - real}"
    for kind, handled in (("sim", sim | {"claim"}), ("real", real)):  # (the sim's claim: unknown until P1.3)
        assert {v.type for v in verbs.on(kind)} <= handled, (kind, {v.type for v in verbs.on(kind)} - handled)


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
            "a = sorted(m for m in ('mujoco', 'coal', 'numpy') if m in sys.modules)\nimport host.powerrules\n"
            "print(a, sorted(m for m in ('mujoco', 'coal') if m in sys.modules))") % str(ROOT)
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[] []", r.stdout  # (powerrules reads wiremsg, which has numpy: no simulator)


def test_real_dispatch_has_no_shadowed_branch(monkeypatch):
    """realcmd.run's if/elif chain names each kind once: a later branch for a kind an earlier one took is dead code (its old `calrun`
    branch and function were, behind `cal or calrun`). Every cal and calrun action goes to host/calverbs.py run."""
    from host import calverbs, realcmd

    f = next(n for n in ast.parse((ROOT / "host/realcmd.py").read_text()).body if isinstance(n, ast.FunctionDef) and n.name == "run")
    chain, node = [], next(n for n in f.body if isinstance(n, ast.If))
    while isinstance(node, ast.If):
        chain.append(node.test)
        node = node.orelse[0] if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If) else None
    alone = [{c.value for n in ast.walk(t) if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "kind"
              for c in n.comparators if isinstance(c, ast.Constant)} for t in chain if not isinstance(t, ast.BoolOp) or isinstance(t.op, ast.Or)]
    taken: set = set()
    for kinds in alone:
        assert not kinds & taken, f"a branch for {kinds & taken} after one that took it"
        taken |= kinds
    assert not hasattr(realcmd, "calrun")
    got = []
    monkeypatch.setattr(realcmd, "leads", lambda *_a: True)
    monkeypatch.setattr(calverbs, "run", lambda live, page, msg: got.append(msg["action"]))
    for action in ("trim", "current", "zero.apply", "restore"):
        realcmd.run(object(), 1, {"type": "calrun", "action": action})
    assert got == ["trim", "current", "zero.apply", "restore"]
