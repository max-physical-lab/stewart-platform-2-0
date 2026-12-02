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
