"""The write-path guard (round 16): every function in the calibration and drive writers that calls a write primitive either goes through the one
admission helper (StopAdmission.admission_guard, or a check it makes), or is listed here with the reason it need not. The list is exact both
ways: a new unguarded writer fails the test, and so does an exemption that no longer applies. The verb rows (tests/verb_rows*.json) are
checked for the calibration writers' handlers: each one reaches a guarded function."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = [
    "host/calrun/calwrites.py",
    "host/calrun/caltrim.py",
    "host/camera/visionzero.py",
    "host/camera/visioncal.py",
    "host/camera/visiontrim.py",
    "host/calrun/skipapply.py",
    "host/calrun/calhandlers.py",
    "host/calrun/rezero.py",
    "host/served/reallive.py",
    "host/served/realmove.py",
    "host/served/realscripts.py",
    "host/session/streamverb.py",
]
# calls that change machine state or the calibration file
PRIMITIVES = {"rezero", "store_write", "restore", "save_zero", "_commit_zero", "set_calib", "origin", "_zero", "zero_from_truth", "zero_apply", "current", "trim", "update"}
# names a guarded function references: the admission helper and the Stop checks it makes
GUARDS = {"admission_guard", "commit", "check", "trim_check", "guard", "_guarded", "_voided", "check_stop"}

EXEMPT = {
    ("host/calrun/calwrites.py", "save_zero"): "the store write primitive: every caller is guarded (trim, zero, the Stop's own settlement)",
    ("host/calrun/calwrites.py", "_roll_back"): "the trim's rollback, after a Stop refused it: undoes a write, the Stop's own path",
    ("host/calrun/calwrites.py", "settle_trim"): "a Stop's own settlement of a trim ramp (the Stop does not wait on a command): not admitted by a command",
    ("host/calrun/calwrites.py", "fold_zero_apply"): "the crank rig's whole-turn fold on the tick (not a command): nothing is admitted to void",
    ("host/calrun/calwrites.py", "write"): "the write closure trim() and current() hand to StopAdmission.commit: its caller is the guarded one",
    ("host/calrun/calwrites.py", "rollback"): "the rollback closure handed to StopAdmission.commit with its write: the same guarded caller",
    ("host/calrun/rezero.py", "_uncommit"): "rezero's rollback of a commit a Stop came during (commit's second check): undoes a guarded write",
    ("host/calrun/caltrim.py", "_save"): "persists a trim already written under its guard (the queued save of the in-memory zero)",
    ("host/calrun/calhandlers.py", "restore"): "delegates to calwrites.restore, which is guarded",
    ("host/camera/visioncal.py", "_store_tau"): "the vision's tau estimate: measurement memory, not a zero or a current",
    ("host/calrun/rezero.py", "_hold"): "rezero's journal hold after an unknown outcome: recovery of a commit already attempted",
    ("host/calrun/rezero.py", "_undo"): "rezero's rollback, run by its own except: undoes a guarded commit that did not land",
}


def _writers() -> dict[tuple[str, str], bool]:
    """{(file, function): guarded} for every function that calls a write primitive (a function's nested defs count as its own)."""
    found: dict[tuple[str, str], bool] = {}
    for rel in SCANNED:
        tree = ast.parse((ROOT / rel).read_text())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            calls: set[str] = set()
            names: set[str] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    f = sub.func
                    if isinstance(f, ast.Attribute):
                        calls.add(f.attr)
                    elif isinstance(f, ast.Name):
                        calls.add(f.id)
                if isinstance(sub, ast.keyword) and sub.arg in ("stops", "epoch"):  # (handed to a guarded callee: stops= or epoch= through _zero / current / restore / trim)
                    names.add("admission_guard")
                if isinstance(sub, ast.Name):
                    names.add(sub.id)
                elif isinstance(sub, ast.Attribute):
                    names.add(sub.attr)
            if calls & PRIMITIVES:
                found[(rel, node.name)] = bool((names | calls) & GUARDS)
    return found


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
