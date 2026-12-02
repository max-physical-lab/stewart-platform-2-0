"""Round 12 #146 / #147: a crank drive's install thaws a Stop's trim freeze at ONE choke point (Engine.installed, called by start_run,
start_move, stream_target, and recover), never by a handler on its own. The guards below read the code (the install call sites and the
thaw call sites) and fail when a new start path is not in the enumerated list, or a thaw bypasses the choke point. The behaviour tests run
each enumerated install path through its real handler and the real Engine, and check the freeze is thawed (or, with a Stop after the
command, kept). The mutation for each path is noted where it is pinned."""

from __future__ import annotations

import ast
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from host.calrun import boardrec
from host.served import realcmd
from host.session import powerverb, scriptverb, streamverb
from tests.livestub import real_live
from tests.test_calwrites import Machine, engine

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "host"

# the install call sites, enumerated from the code (file, enclosing function): a new one must be added here, and thaw through the choke
START_CALLS = {
    ("host/cranklevel/rigverbs.py", "move"),
    ("host/cranklevel/rigverbs.py", "script"),
    ("host/cranklevel/rigverbs.py", "stream"),
    ("host/calrun/boardrec.py", "_run"),
}
RECOVER_CALLS = {("host/cranklevel/rigverbs.py", "run")}  # recover.begin is an install: the choke is called right after it
# the thaw call sites: the choke (the platform's drive and trial installs, each under its own lock) and nothing else
THAW_CALLS = {
    ("host/served/reallive.py", "drive"),
    ("host/served/realmodes.py", "install_trial"),
}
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
            return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == attr for n in ast.walk(fn))
    return False


def test_every_crank_install_call_site_is_enumerated():
    """A start path added anywhere under host/ must be listed here (with its choke call), so a new one cannot forget the freeze."""
    assert _calls("", {"start_run", "start_move", "stream_target"}) == START_CALLS


def test_the_recover_install_is_enumerated():
    recover_sites = {(f, fn) for f, fn in _calls("", {"begin"}) if f == "host/cranklevel/rigverbs.py"}
    assert recover_sites == RECOVER_CALLS


def test_each_crank_install_method_calls_the_choke():
    for name in ("start_run", "start_move", "stream_target"):
        assert _has_call("host/cranklevel/rigengine.py", name, "installed"), f"Engine.{name} installs without the choke (installed)"
    assert _has_call("host/cranklevel/rigverbs.py", "run", "installed"), "recover's install does not reach the choke"


def test_the_platform_thaws_only_at_its_install_points():
    assert _calls("", {"thaw_if_no_stop"}) == THAW_CALLS
    assert _calls("", {"drive"}) & PLATFORM_DRIVE_CALLERS == PLATFORM_DRIVE_CALLERS


def test_the_crank_choke_is_wired_by_the_served_rig():
    src = (ROOT / "host/served/realbuild.py").read_text(encoding="utf-8")
    assert "crank.on_install = live.stops.thaw_if_no_stop" in src, "the crank rig's install hook is not the Stop admission's thaw"


# ---- behaviour: each enumerated install through its real handler and the real Engine ----

def _served(tmp_path, machine: Machine):
    live = real_live(None, lambda msg: None)
    host = SimpleNamespace(trim_frozen=False, mode=None, cal=None, trim=None, setpoint=np.zeros(6))
    live.session = SimpleNamespace(host=host, machine=None, runner=SimpleNamespace(lock=threading.RLock()),
                                   calib=SimpleNamespace(rev=7), geom=None, log=SimpleNamespace(add=lambda *a, **k: None))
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
    return SimpleNamespace(live=False, phase="done", over=lambda t: True, scale=1.0, end=lambda *a, **k: None, t0=0.0, want=True, **fields)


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
    monkeypatch.setattr(recover, "_qok", lambda eng: 0)  # (a fault with no leg angle valid: the recover has work)
    live, host, eng = _served(tmp_path, Machine(state="fault"))
    _stop(live)
    powerverb.power(live, {"type": "power", "action": "recover"})
    assert host.trim_frozen is False, "a crank recover's install did not thaw the Stop's freeze"


def test_a_board_record_run_thaws_the_freeze(tmp_path):
    """#146: the record's runs install drives on their own thread; each run's install thaws a Stop's freeze that came before the record."""
    live, host, eng = _served(tmp_path, Machine())
    eng.make_run = lambda req, dur, seq: _run_stub()
    _stop(live)
    rec = boardrec.Record(name="t", epoch=live.stops.epoch, eng=eng, lock=eng.lock, camd=lambda path: {"ok": True}, th_pose0=np.zeros(6),
                          blocks=[np.zeros((1, 6))], poses=1, scale=0.5, calib_rev=7, rig_sha=None, dir=tmp_path,
                          check_stop=lambda: live.stops.check(live.stops.epoch))
    rec._run()
    assert host.trim_frozen is False, "a board record's run did not thaw the Stop's freeze"
    assert rec.runs, "the record started no run"


# #177: the guards above key on call names, so a drive install that writes the drive state directly (no start_* call, no installed())
# passes them. The drive state is derived: an attribute an install (an Engine method that calls installed, or recover's climb) sets to a value
# and that rests at None (Engine's constructor, or a clear anywhere under host/). Every write of a value to one of them must sit in a writer
# listed here, so a new one (a jog that sets ramp_deg) fails until it is listed and reaches the choke.
DRIVE_STATE_WRITERS = {
    ("host/cranklevel/rigengine.py", "start_run"),
    ("host/cranklevel/rigengine.py", "start_move"),
    ("host/cranklevel/rigengine.py", "stream_target"),
    ("host/safety/recover.py", "begin"),  # recover's install is the choke's: installed() right after (rigverbs.run)
    ("host/safety/recover.py", "step"),  # the climb sets recovering
    ("host/calrun/calwrites.py", "trim"),  # a calibration trim's ramp: refused while a Stop froze the trim (trim_check), no thaw
}


def _assigns(node: ast.AST) -> list[tuple[str, bool]]:
    """(attribute, set to None?) for each attribute an assignment or annotated assignment writes, tuple targets paired with tuple values."""
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Attribute):
        return [(node.target.attr, node.value is None or (isinstance(node.value, ast.Constant) and node.value.value is None))]
    if not isinstance(node, ast.Assign):
        return []
    out: list[tuple[str, bool]] = []
    for tgt in node.targets:
        if isinstance(tgt, ast.Tuple) and isinstance(node.value, ast.Tuple) and len(tgt.elts) == len(node.value.elts):
            pairs = zip(tgt.elts, node.value.elts, strict=True)
        else:
            pairs = [(t, node.value) for t in (tgt.elts if isinstance(tgt, ast.Tuple) else [tgt])]
        for t, v in pairs:
            if isinstance(t, ast.Attribute):
                out.append((t.attr, isinstance(v, ast.Constant) and v.value is None))
    return out


def _trees() -> dict[Path, ast.AST]:
    return {p: ast.parse(p.read_text(encoding="utf-8")) for p in HOST.rglob("*.py")}


def _drive_state(trees: dict[Path, ast.AST]) -> set[str]:
    installs: set[str] = set()
    for path, tree in trees.items():
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            calls_installed = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "installed" for n in ast.walk(fn))
            climb = path.name == "recover.py" and fn.name == "step"
            if (path.name == "rigengine.py" and calls_installed) or climb:
                installs |= {a for n in ast.walk(fn) for a, is_none in _assigns(n) if not is_none}
    rests: set[str] = {a for tree in trees.values() for n in ast.walk(tree) for a, is_none in _assigns(n) if is_none}
    return installs & rests


def test_the_drive_state_is_written_only_by_the_enumerated_installs():
    """#177: a function that writes a value into the drive state (ramp_deg, stream_rad, run, recovering, ...) is an install: it is listed."""
    trees = _trees()
    fields = _drive_state(trees)
    assert {"run", "ramp_deg", "stream_rad", "recovering"} <= fields, f"the derived drive state lost a field: {sorted(fields)}"
    writers = {(str(p.relative_to(ROOT)), fn.name) for p, tree in trees.items() for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
               for n in ast.walk(fn) if any(a in fields and not is_none for a, is_none in _assigns(n))}
    assert writers == DRIVE_STATE_WRITERS, f"drive-state writers changed (a new install must reach installed() and be listed): {sorted(writers ^ DRIVE_STATE_WRITERS)}"
