"""Round 12 #146 / #147: a crank drive's install thaws a Stop's trim freeze at ONE choke point (Engine.installed, called by start_run,
start_move, stream_target, and recover), never by a handler on its own. The guards below read the code (the install call sites and the
thaw call sites) and fail when a new start path is not in the enumerated list, or a thaw bypasses the choke point. The behaviour tests run
each enumerated install path through its real handler and the real Engine, and check the freeze is thawed (or, with a Stop after the
command, kept). The mutation for each path is noted where it is pinned."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from host.calrun import boardrec
from host.served import realcmd
from host.session import powerverb, scriptverb, streamverb
from tests.livestub import real_live, resting_machine, session_stub
from tests.test_calwrites import Machine, engine

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "host"

# the install call sites, enumerated from the code (file, enclosing function): a new one must be added here, and thaw through the choke
START_CALLS = {
    ("host/cranklevel/rigverbs.py", "move"),
    ("host/cranklevel/rigverbs.py", "script"),
    ("host/cranklevel/rigverbs.py", "stream"),
    ("host/calrun/boardrec.py", "run"),
}
RECOVER_CALLS = {
    ("host/cranklevel/rigverbs.py", "run")
}  # recover.begin is an install: the choke is called right after it
# the thaw call sites: the choke (the platform's drive and trial installs, each under its own lock) and nothing else
THAW_CALLS = {("host/served/reallive.py", "drive"), ("host/served/realmodes.py", "install_trial")}
# the platform's installs go through drive() or the trial install; the crank's through Engine.installed (the one choke)
PLATFORM_DRIVE_CALLERS = {
    ("host/served/realscripts.py", "start"),
    ("host/served/realmove.py", "start"),
    ("host/session/streamverb.py", "_platform"),
}


def _calls(rel_path: str, attr_names: set[str]) -> set[tuple[str, str]]:
    """(file, enclosing function) of every call of an attribute named in `attr_names`, in every module under host/."""
    found: set[tuple[str, str]] = set()
    for path in HOST.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in attr_names:
                    found.add((str(path.relative_to(ROOT)), fn.name))
    return found


def _has_call(rel_path: str, fn_name: str, attr: str) -> bool:
    tree = ast.parse((ROOT / rel_path).read_text(encoding="utf-8"))
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef) and fn.name == fn_name:
            return any(
                isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == attr
                for n in ast.walk(fn)
            )
    return False


def test_every_crank_install_call_site_is_enumerated():
    """A start path added anywhere under host/ must be listed here (with its choke call), so a new one cannot forget the freeze."""
    assert _calls("", {"start_run", "start_move", "stream_target"}) == START_CALLS


def test_the_recover_install_is_enumerated():
    recover_sites = {(f, fn) for f, fn in _calls("", {"begin"}) if f == "host/cranklevel/rigverbs.py"}
    assert recover_sites == RECOVER_CALLS


def test_each_crank_install_method_calls_the_choke():
    for name in ("start_run", "start_move", "stream_target"):
        assert _has_call("host/cranklevel/rigengine.py", name, "installed"), (
            f"Engine.{name} installs without the choke (installed)"
        )
    assert _has_call("host/cranklevel/rigverbs.py", "run", "installed"), "recover's install does not reach the choke"


def test_the_platform_thaws_only_at_its_install_points():
    assert _calls("", {"thaw_if_no_stop"}) == THAW_CALLS
    assert _calls("", {"drive"}) & PLATFORM_DRIVE_CALLERS == PLATFORM_DRIVE_CALLERS


def test_the_crank_choke_is_wired_by_the_served_rig():
    src = (ROOT / "host/served/realbuild.py").read_text(encoding="utf-8")
    assert any(
        isinstance(node, ast.Assign)
        and [ast.unparse(target) for target in node.targets] == ["live.crank.on_install"]
        and ast.unparse(node.value) == "live.stops.thaw_if_no_stop"
        for node in ast.walk(ast.parse(src))
    ), "the crank rig's install hook is not the Stop admission's thaw"


# ---- behaviour: each enumerated install through its real handler and the real Engine ----


def _served(tmp_path, machine: Machine):
    live = real_live(None, lambda msg: None)
    host = SimpleNamespace(trim_frozen=False, mode=None, cal=None, trim=None, setpoint=np.zeros(6))
    live.session = session_stub(
        host=host,
        machine=resting_machine(),  # (the driving gate reads its holds and zeros)
        calib=SimpleNamespace(rev=7),
        geom=None,
    )
    live.vision = None
    eng = engine(tmp_path, machine, _calib(tmp_path))
    eng.run_seq = 0
    eng.on_install = live.stops.thaw_if_no_stop  # the served rig's wiring (realbuild.attach)
    live.crank = eng
    return live, host, eng


def _calib(tmp_path):
    from tests.calfixtures import GOOD
    from host.link import calmodel

    return calmodel.validate(GOOD)


def _stop(live) -> None:
    live.stops.admit("stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset())
    live.stops.give_token()


def _run_stub(**fields):
    return SimpleNamespace(
        live=False, phase="done", over=lambda t: True, scale=1.0, end=lambda *a, **k: None, t0=0.0, want=True, **fields
    )


def test_a_crank_move_thaws_the_freeze(tmp_path):
    live, host, eng = _served(tmp_path, Machine())
    _stop(live)
    assert host.trim_frozen
    realcmd.move(live, 1, {"type": "move", "target": 5.0, "speed": 0.2})
    assert host.trim_frozen is False, "a crank move's install did not thaw the Stop's freeze"


def test_a_crank_stream_thaws_the_freeze(tmp_path):
    live, host, eng = _served(tmp_path, Machine())
    _stop(live)
    streamverb.stream(live, 1, {"type": "stream", "target": 3.0})
    assert host.trim_frozen is False, "a crank stream's install did not thaw the Stop's freeze"


def test_a_crank_script_thaws_the_freeze(tmp_path, monkeypatch):
    live, host, eng = _served(tmp_path, Machine())
    eng.make_run = lambda req, dur, seq: _run_stub()
    _stop(live)
    scriptverb.script(live, 1, {"type": "script", "name": "arrive", "to": [1.0] * 6, "peak": 10.0})
    assert host.trim_frozen is False, "a crank script's install did not thaw the Stop's freeze"


def test_a_crank_recover_thaws_the_freeze(tmp_path, monkeypatch):
    from host.safety import recover

    monkeypatch.setattr(recover, "qok", lambda eng: 0)  # (a fault with no leg angle valid: the recover has work)
    live, host, eng = _served(tmp_path, Machine(state="fault"))
    _stop(live)
    powerverb.power(live, {"type": "power", "action": "recover"})
    assert host.trim_frozen is False, "a crank recover's install did not thaw the Stop's freeze"


def test_a_board_record_run_thaws_the_freeze(tmp_path):
    """#146: the record's runs install drives on their own thread; each run's install thaws a Stop's freeze that came before the record."""
    live, host, eng = _served(tmp_path, Machine())
    eng.make_run = lambda req, dur, seq: _run_stub()
    _stop(live)
    rec = boardrec.Record(
        name="t",
        epoch=live.stops.epoch,
        eng=eng,
        lock=eng.lock,
        camd=lambda path: {"ok": True},
        th_pose0=np.zeros(6),
        blocks=[np.zeros((1, 6))],
        poses=1,
        scale=0.5,
        calib_rev=7,
        rig_sha=None,
        dir=tmp_path,
        check_stop=lambda: live.stops.check(live.stops.epoch),
    )
    rec.run()
    assert host.trim_frozen is False, "a board record's run did not thaw the Stop's freeze"
    assert rec.runs, "the record started no run"


# #177 / #186: the drive state is declared in Engine (DRIVE_STATE, NON_DRIVE_STATE, host/cranklevel/rigengine.py). The guards read those
# declarations from the AST. Every attribute an Engine owns, and every attribute a host module writes on an engine (eng.x, self.eng.x), must be
# declared; a write of a value to a drive-state attribute, anywhere under host/, must sit in an enumerated writer. A new field is a decision.
DRIVE_STATE_WRITERS = {
    ("host/cranklevel/rigengine.py", "start_run"),
    ("host/cranklevel/rigengine.py", "start_move"),
    ("host/cranklevel/rigengine.py", "stream_target"),
    (
        "host/safety/recover.py",
        "begin",
    ),  # recover's install sets recovering; installed() follows it in rigverbs.run (the choke)
    ("host/safety/recover.py", "step"),  # the climb sets recovering
    (
        "host/calrun/calwrites.py",
        "_publish_trim",
    ),  # a calibration trim's ramp install (#230: staged in trim, published under eng.lock after the Stop check)
}


def _declared(name: str) -> tuple[str, ...]:
    """The string tuple Engine declares as `name` (read from the AST: the declaration is the source of truth)."""
    tree = ast.parse((ROOT / "host/cranklevel/rigengine.py").read_text(encoding="utf-8"))
    engine = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Engine")
    for node in engine.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            assert isinstance(node.value, ast.Tuple), f"Engine.{name} is not a literal tuple"
            return tuple(
                str(e.value) for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
            )
    raise AssertionError(f"Engine declares no {name}")


def _assigned_attrs(node: ast.AST) -> list[ast.Attribute]:
    """Every attribute an assignment (plain, annotated or augmented) writes, tuple targets included."""
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = [node.target]
    else:
        return []
    out = []
    for tgt in targets:
        for t in tgt.elts if isinstance(tgt, ast.Tuple) else [tgt]:
            if isinstance(t, ast.Attribute):
                out.append(t)
    return out


def _value_writes(node: ast.AST) -> set[str]:
    """The attributes an assignment sets to a value other than None (a bare None is a clear; an augmented assignment is a write)."""
    if isinstance(node, ast.AnnAssign):
        return {t.attr for t in _assigned_attrs(node) if node.value is not None and not _is_none(node.value)}
    if isinstance(node, ast.Assign):
        return {
            t.attr
            for tgt in node.targets
            for t, v in _target_values(tgt, node.value)
            if isinstance(t, ast.Attribute) and not _is_none(v)
        }
    return {t.attr for t in _assigned_attrs(node)}


def _target_values(tgt: ast.expr, value: ast.expr) -> list[tuple[ast.expr, ast.expr]]:
    """Each target paired with the value it receives (tuple targets paired with tuple values)."""
    if isinstance(tgt, ast.Tuple) and isinstance(value, ast.Tuple) and len(tgt.elts) == len(value.elts):
        return list(zip(tgt.elts, value.elts, strict=True))
    return [(t, value) for t in (tgt.elts if isinstance(tgt, ast.Tuple) else [tgt])]


def _is_none(v: ast.expr) -> bool:
    return isinstance(v, ast.Constant) and v.value is None


def _is_engine_base(base: ast.expr) -> bool:
    return (isinstance(base, ast.Name) and base.id == "eng") or (isinstance(base, ast.Attribute) and base.attr == "eng")


def _host_trees() -> dict[Path, ast.AST]:
    return {p: ast.parse(p.read_text(encoding="utf-8")) for p in HOST.rglob("*.py")}


def test_every_engine_attribute_and_engine_write_is_declared():
    """#186: an attribute the Engine assigns (self.x), or a host module writes on an engine (eng.x), is declared drive or non-drive state."""
    drive, non = _declared("DRIVE_STATE"), _declared("NON_DRIVE_STATE")
    assert not set(drive) & set(non), f"declared both drive and non-drive: {sorted(set(drive) & set(non))}"
    declared = set(drive) | set(non)
    owned = {
        t.attr
        for t in (
            a
            for n in ast.walk(ast.parse((ROOT / "host/cranklevel/rigengine.py").read_text(encoding="utf-8")))
            for a in _assigned_attrs(n)
        )
        if isinstance(t.value, ast.Name) and t.value.id == "self"
    }
    written = {
        t.attr
        for tree in _host_trees().values()
        for n in ast.walk(tree)
        for t in _assigned_attrs(n)
        if _is_engine_base(t.value)
    }
    undeclared = sorted((owned | written) - declared)
    assert not undeclared, (
        f"Engine attributes not declared as drive or non-drive state (declare them in Engine): {undeclared}"
    )


def test_the_drive_state_is_written_only_by_the_enumerated_installs():
    """#177: a write of a value to a declared drive-state attribute, anywhere under host/, is an install: it is listed here."""
    drive = set(_declared("DRIVE_STATE"))
    assert {"run", "ramp_deg", "stream_rad", "recovering"} <= drive, (
        f"the declared drive state lost a field: {sorted(drive)}"
    )
    writers = {
        (str(p.relative_to(ROOT)), fn.name)
        for p, tree in _host_trees().items()
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef)
        for n in ast.walk(fn)
        if _value_writes(n) & drive
    }
    assert writers == DRIVE_STATE_WRITERS, (
        f"drive-state writers changed (an install must reach installed() and be listed): {sorted(writers ^ DRIVE_STATE_WRITERS)}"
    )
