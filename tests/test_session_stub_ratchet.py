"""The session-stub ratchet (moved out of tests/test_repo_rules.py, round 18 split): a test's session fake is built by tests/livestub.py
session_stub (the served Session's teardown surface), or it is on SESSION_STUBS with its debt. The count is exact both ways."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


# Hand-written session stubs per tests/ file (a SimpleNamespace with a `runner`, or a value assigned to `.session` that is not session_stub):
# each one is a fake of host/served/realsession.py's Session that can drift from it (#171, #172: a missing `runner` failed three tests and
# hid a real demote check). Exact, like OVER: a new one fails (build it with tests/livestub.py session_stub), a fixed one fails until the
# number drops here too. Debt: migrate these to session_stub and delete the entries.
SESSION_STUBS: dict[str, int] = {
    "readiness_fixtures.py": 1,
    "test_caltrim.py": 2,
    "test_calwrites.py": 1,
    "test_certify_warm.py": 1,
    "test_certify_watch.py": 2,
    "test_crank_install_choke.py": 2,
    "test_crank_trim_freeze.py": 1,
    "test_crankrig_engine.py": 1,
    "test_follow_verb_path.py": 3,
    "test_follow_window.py": 3,
    "test_gate_rows.py": 2,
    "test_handler_registry.py": 1,
    "test_hold_finish_thread.py": 4,
    "test_holdtap.py": 3,
    "test_modectx.py": 2,
    "test_modegate_reads.py": 1,
    "test_platform_stop_lock.py": 1,
    "test_power_dispatch.py": 1,
    "test_readiness_push.py": 6,
    "test_readiness_push_faults.py": 2,
    "test_real_stop_epoch.py": 2,
    "test_real_stop_modes.py": 1,
    "test_real_stream.py": 1,
    "test_realwall.py": 1,
    "test_relink_swap.py": 3,
    "test_script_verb.py": 1,
    "test_shadow_feed.py": 1,
    "test_stop_admission_latency.py": 2,
    "test_stop_install_window.py": 1,
    "test_stop_never_lost.py": 3,
    "test_stream_verb.py": 1,
    "test_trial_finish.py": 2,
    "test_vision_stream_guard.py": 2,
    "test_visiontrim.py": 1,
}


def _hand_written_session_stubs(tree: ast.AST) -> int:
    def callee(f: ast.expr) -> str:
        return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""

    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and callee(node.func) == "SimpleNamespace" and any(k.arg == "runner" for k in node.keywords):
            n += 1
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Attribute) and t.attr == "session" for t in node.targets):
            value = node.value
            if isinstance(value, ast.Call) and callee(value.func) == "cast" and len(value.args) == 2:
                value = value.args[1]  # (cast(Any, X) is X)
            if isinstance(value, ast.Call) and callee(value.func) != "session_stub":
                n += 1
    return n


def test_no_new_hand_written_session_stubs() -> None:
    """A test's session fake is built by tests/livestub.py session_stub (the served Session's teardown surface), or it is on the ratchet."""
    counts = {}
    for p in sorted((ROOT / "tests").glob("*.py")):
        n = _hand_written_session_stubs(ast.parse(p.read_text(encoding="utf-8"), filename=str(p)))
        if n:
            counts[p.name] = n
    grew = {f: (SESSION_STUBS.get(f, 0), n) for f, n in counts.items() if n > SESSION_STUBS.get(f, 0)}
    assert not grew, f"new hand-written session stubs (use tests/livestub.py session_stub), (ratchet, now): {grew}"
    shrank = {f: (n, counts.get(f, 0)) for f, n in SESSION_STUBS.items() if counts.get(f, 0) != n}
    assert not shrank, f"the count moved (set SESSION_STUBS to the real number): {shrank}"


def test_session_stub_has_the_teardown_surface_the_served_session_reads() -> None:
    """session_stub carries what the teardown reads of a Session: the runner (its lock, failed, mark, since), the log, the machine and the host."""
    from tests.livestub import session_stub

    s = session_stub()
    assert s.runner.failed is None and hasattr(s.runner.lock, "__enter__") and callable(s.runner.since) and callable(s.runner.mark)
    assert callable(s.log.add) and hasattr(s, "machine") and s.host is None
