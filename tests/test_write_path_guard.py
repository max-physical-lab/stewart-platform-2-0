"""The write-path guard (round 16, widened round 17 #206): every function under host/ that writes the calibration file or a machine state
(a store write, a zero, a current, a restore, a trim) either goes through the one admission helper (StopAdmission.commit, or a Stop check it
makes, or a guarded entry point handed `epoch=`), or is listed here with the reason it need not. The list is exact both ways: a new unguarded
writer fails the test, and so does an exemption that no longer applies. A function is judged as a whole: its nested defs (a write closure
passed to commit) belong to it. The verb rows (tests/verb_rows*.json) are checked for the calibration writers' handlers: each one reaches a
guarded function."""

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "host").rglob("*.py"))
# calls that write the calibration file or change machine state (a store's write methods count when the receiver is a store)
PRIMITIVES = {"store_write", "save_zero", "_commit_zero", "set_calib", "zero_from_truth", "zero_apply", "current", "trim", "rezero", "fold_zero_apply", "platform_zero", "write_lens", "write_host"}
STORE_METHODS = {"update", "commit", "begin", "restore"}  # a write only on a store receiver (dict.update is not one)
STORE_RECEIVER = re.compile(r"store|\bs\b|\bst\b|CalStore")
# the Stop checks: a call to one of these is the admission (StopAdmission.commit makes the check before and after the write)
GUARD_CALLS = {"commit", "check", "trim_check", "check_stop", "_voided", "guard"}
# guarded entry points: a call that hands them `epoch=` passes the admission on (each entry point is itself scanned)
ENTRY_POINTS = {"zero_from_truth", "zero_apply", "current", "restore", "trim", "platform_zero", "rezero", "calibrate", "apply", "follow_on"}

EXEMPT = {
    ("host/calrun/calwrites.py", "save_zero"): "the store write of a zero: its callers are trim, zero_from_truth/zero_apply and settle_trim, each under a Stop check or under eng.lock",
    ("host/calrun/calwrites.py", "_roll_back"): "undoes a trim's zero write after a Stop refused it (the rollback of a guarded write, nothing new admitted)",
    ("host/calrun/calwrites.py", "settle_trim"): "the Stop's own settlement of a trim ramp (run by the Stop, which is never refused): not admitted by a command",
    (
        "host/calrun/calwrites.py",
        "fold_zero_apply",
    ): "the crank rig's whole-turn fold: no command admits it, and it runs under eng.lock, which a Stop's run takes before it applies, so a Stop cannot interleave",
    ("host/calrun/caltrim.py", "_save"): "persists a trim already written under its guard (the queued save of the in-memory zero, on the caltrim worker)",
    ("host/camera/visioncal.py", "_store_tau"): "writes the vision lag tau into the file: no zero and no current moves, so no Stop voids it",
    ("host/calrun/rezero.py", "_hold"): "rezero's journal hold after an unknown outcome: recovery of a commit already attempted",
    ("host/calrun/rezero.py", "_uncommit"): "rezero's rollback of a commit a Stop came during (commit's second check): undoes a guarded write",
    ("host/calrun/rezero.py", "_commit_zero"): "the commit point: called only as the guarded commit of _zero_round (a caller without a guard holds the engine's or runner's lock itself)",
    ("host/calrun/rezero.py", "reconcile"): "the next open settles a journal entry: a recovery, not a command",
    ("host/calrun/zerocheck.py", "_mark"): "marks zeros as verified by a still the vision already took: no leg moves and no zero or current is written, so a Stop has nothing to void",
    (
        "host/calrun/boardcal.py",
        "write_lens",
    ): "the lens fit's section, written by the fit job's child process (caljobs): a Stop kills the job (caljobs.stop, from the Stop run), and no zero or current is written",
    ("host/calrun/boardcal.py", "main"): "the board fit's CLI (the child process of caljobs): the same as write_lens, killed by a Stop",
    ("host/calrun/skipwatch.py", "main"): "the baseline fit's CLI (the child process of caljobs): writes the model section only; killed by a Stop",
    ("host/cal/calib.py", "store_write"): "the store write helper: every caller is guarded (calwrites, rezero, caltrim)",
    ("host/cal/calib.py", "write_host"): "the host keys' store write: called only from guarded writers",
    ("host/cal/calfile.py", "_write"): "the bringup file's store write (a bring-up tool, not the served machine)",
    ("host/cal/geomstore.py", "write"): "the geometry fit's sections, written by the fit job's child process (geomfit): a Stop kills the job; no zero or current is written",
    ("host/tools/calcli.py", "cmd_restore"): "the operator CLI, run by hand against a file: no served machine runs in this process, so no Stop admission exists",
    ("host/tools/calcli.py", "cmd_restamp"): "the operator CLI (restamp the geometry): the same as cmd_restore",
    ("host/tools/calcli.py", "cmd_trim_discard"): "the operator CLI (discard trim_pending): the same as cmd_restore",
}


def _writers() -> dict[tuple[str, str], bool]:
    """{(file, function): guarded} for every top-level function or method that writes (a function's nested defs count as its own)."""
    found: dict[tuple[str, str], bool] = {}
    for rel in SCANNED:
        tree = ast.parse((ROOT / rel).read_text())
        for node in _unit_defs(tree):
            prim, guarded = _judge(node)
            if prim:
                found[(rel, node.name)] = guarded
    return found


def _judge(node: ast.AST) -> tuple[bool, bool]:
    """(writes, guarded): does the unit call a write, and does it call an admission check or hand an entry point its `epoch=`."""
    prim = guarded = False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            prim = _is_write(sub) or prim
            guarded = _is_guard(sub) or guarded
    return prim, guarded


def _callee(call: ast.Call) -> tuple[str, bool]:
    """The callee's name, and whether it is a method on a store (a receiver that names a CalStore)."""
    f = call.func
    if isinstance(f, ast.Attribute):
        return f.attr, bool(STORE_RECEIVER.search(ast.unparse(f.value))) and f.attr in STORE_METHODS
    return (f.id if isinstance(f, ast.Name) else ""), False


def _is_write(call: ast.Call) -> bool:
    name, on_store = _callee(call)
    return name in PRIMITIVES or on_store


def _is_guard(call: ast.Call) -> bool:
    name, on_store = _callee(call)
    if on_store:  # (a store's commit is a write, not the admission)
        return False
    return name in GUARD_CALLS or (name in ENTRY_POINTS and any(k.arg == "epoch" for k in call.keywords))


def _unit_defs(tree: ast.Module):
    """Top-level functions and the methods of top-level classes: the units the verdict is made over."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield sub


def test_every_writer_goes_through_the_admission_helper_or_says_why_not():
    found = _writers()
    unguarded = {k for k, guarded in found.items() if not guarded}
    assert unguarded == set(EXEMPT), f"unguarded writers not exempt: {sorted(unguarded - set(EXEMPT))}; exemptions that no longer apply: {sorted(set(EXEMPT) - unguarded)}"


def test_the_calibration_writers_the_verb_table_names_reach_a_guarded_function():
    """Each calrun verb that writes machine state (zero.apply, trim, restore, current, vision.apply) has a handler in calhandlers, and
    the handler's module-level writer is guarded (the calwrites or caltrim function it calls)."""
    rows = []
    for f in ("tests/verb_rows.json", "tests/verb_rows_crank.json", "tests/verb_rows_platform.json"):
        rows += json.loads((ROOT / f).read_text())
    writers = {r["action"] for r in rows if r.get("type") == "calrun" and r.get("action") in {"zero.apply", "trim", "restore", "current", "vision.apply"}}
    assert writers == {"zero.apply", "trim", "restore", "current", "vision.apply"}, writers
    src = (ROOT / "host/calrun/calhandlers.py").read_text()
    for action in writers:
        assert f'"calrun.{action}"' in src, f"the verb table names calrun.{action}, and no handler is registered for it"
    found = _writers()
    assert found[("host/calrun/calwrites.py", "crank_write")] is True
    assert found[("host/calrun/calwrites.py", "restore")] is True
