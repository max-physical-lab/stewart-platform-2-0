"""The write-path guard (rounds 16-18). Every function under host/ that writes the calibration file or a machine state (a store write, a zero,
a current, a restore, a trim) is one of: guarded (it calls `.commit(` on the Stop admission, which is the one Stop check, or hands an entry point
that is itself guarded `epoch=`), or listed in EXEMPT with the reason it need not be. The list is exact both ways: a new unguarded writer fails,
and so does an exemption that no longer applies.

What the scan resolves (round 18 #214): calls by name and by attribute (`self.f(`, `eng.f(`, `mod.f(`); same-module helpers, transitively (a
helper that writes makes its callers writers; a helper that commits guards its callers); aliases and partials (`f = save_zero`,
`functools.partial(save_zero, ...)`). A function's nested defs belong to it (a write closure passed to commit).

What it CANNOT see, and so the reviewer's job: a write reached through a variable holding a callable passed across modules or stored on an
object, through getattr/dynamic dispatch, through a helper in another module's helper (one module's closure is judged where it is defined,
not at the call site across modules), through a child process (caljobs' fits and the lens: their writes are judged where the fit's own module
writes, and a Stop kills them), or through a store method that is not named in STORE_METHODS. The verb rows (tests/verb_rows*.json) are
checked for the calibration writers' handlers: each one reaches a guarded function."""

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "host").rglob("*.py"))
# calls that write the calibration file or change machine state (a store's write methods count when the receiver is a store)
PRIMITIVES = {
    "store_write",
    "save_zero",
    "_commit_zero",
    "set_calib",
    "zero_from_truth",
    "zero_apply",
    "current",
    "trim",
    "rezero",
    "fold_zero_apply",
    "platform_zero",
    "write_lens",
    "write_host",
    "save_snapshot",
}
STORE_METHODS = {"update", "commit", "begin", "restore"}  # a write only on a store receiver (dict.update is not one)
STORE_RECEIVER = re.compile(r"store|\bs\b|\bst\b|CalStore")
# the admission: a call to `.commit(` on the Stop admission (a store's commit is a write, not this)
GUARD_CALLS = {"commit"}
# guarded entry points: a call that hands them `epoch=` passes the admission on (each entry point is itself scanned)
ENTRY_POINTS = {"zero_from_truth", "zero_apply", "current", "restore", "trim", "platform_zero", "rezero", "calibrate", "apply", "follow_on"}

EXEMPT = {
    ("host/calrun/calwrites.py", "save_zero"): "the store write of a zero: its callers are trim, zero_from_truth/zero_apply and settle_trim, each under a Stop check or under eng.lock",
    ("host/calrun/calwrites.py", "settle_trim"): "the Stop's own settlement of a trim ramp (run by the Stop, which is never refused): not admitted by a command",
    (
        "host/calrun/calwrites.py",
        "fold_zero_apply",
    ): "the crank rig's whole-turn fold: no command admits it; it runs on the tick under eng.lock, and its Enable is checked against the Stop count taken at the fold's start (rigfold.fold_zero, round 19 #219), so a Stop during the fold refuses the Enable",
    (
        "host/calrun/caltrim.py",
        "save_snapshot",
    ): "persists the in-memory zero under the runner's lock, snapshot and write in one section (round 18 #210): the value written is the current one, and a Stop's hold waits for that lock, so no Stop check is needed",
    (
        "host/calrun/caltrim.py",
        "_update_with_retry",
    ): "the store write of save_snapshot's optimistic publish, called WITHOUT the runner's lock (round 19 #217): it writes the running zero it was given; save_snapshot re-publishes under the lock when the running zero changed, so the stale write is never kept",
    ("host/calrun/caltrim.py", "_drain"): "the caltrim worker's loop: it runs save_snapshot (exempt above), and nothing else",
    (
        "host/calrun/rezero.py",
        "rezero",
    ): "a re-zero: its caller (calwrites.zero_from_truth) holds the engine's lock and passes the Stop count through StopAdmission.commit before the first move; nothing here is admitted on its own",
    ("host/calrun/rezero.py", "zero_round"): "one round of rezero (see rezero): under the same lock, after the caller's Stop check",
    (
        "host/calrun/rezero.py",
        "_undo_failed",
    ): "rezero's failure path for a non-Stop failure before its commit: undoes ORIGIN under the caller's lock; reached only from rezero (see rezero), never on a Stop",
    ("host/calrun/zerocheck.py", "run"): "the zero check, by a still taken after a re-zero: marks the zeros verified; no leg moves and no zero or current is written",
    ("host/camera/visioncal.py", "measure_tau"): "the vision's tau measurement written into the file (_store_tau): no zero or current moves, so no Stop has anything to void",
    ("host/camera/visioncal.py", "verb"): "the vision's measurement verb (its tau write is _store_tau's): no zero or current moves",
    ("host/cal/calfile.py", "record"): "the bring-up tool's own file writer (host/cal/calfile.py, run by hand): not the served machine",
    ("host/cal/calfile.py", "set_section"): "the bring-up tool's own file writer (as record)",
    ("host/tools/calcli.py", "main"): "the operator CLI's dispatch (its writes are the cmd_* functions above)",
    ("host/camera/visioncal.py", "_store_tau"): "writes the vision lag tau into the file: no zero and no current moves, so no Stop voids it",
    ("host/calrun/rezero.py", "_hold"): "rezero's journal hold after an unknown outcome: recovery of a commit already attempted",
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
    """{(file, function): guarded} for every unit (top-level function or method) that writes, closed over its same-module helpers."""
    found: dict[tuple[str, str], bool] = {}
    for rel in SCANNED:
        units = {n.name: n for n in unit_defs(ast.parse((ROOT / rel).read_text()))}
        facts = {name: direct(node) for name, node in units.items()}
        for name in units:
            prim, guard = closed(name, facts, frozenset())
            if prim:
                found[(rel, name)] = guard
    return found


def direct(node: ast.AST) -> tuple[bool, bool, set[str]]:
    """(writes, guarded, callees) of a unit's own body (its nested defs included): the callees are the names it calls or aliases. A callee
    counts as guarding this unit only when this unit passes it its `epoch` (the admission goes on through the call, see closed)."""
    prim = guard = False
    callees: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            p, g = _call_facts(sub, callees)
            prim, guard = prim or p, guard or g
        elif _is_alias(sub):  # an alias: f = save_zero
            prim = True
    return prim, guard, callees


def _commits_under_lock(sub: ast.Call) -> bool:
    """`stops.commit(epoch, lock, write)`: the admission takes the writer's lock itself (round 19 #221), so the call names it: the second
    argument is a lock (its expression ends in `lock`). A commit without it is not a guard."""
    return len(sub.args) >= 3 and ast.unparse(sub.args[1]).split(".")[-1].endswith("lock")


def _call_facts(sub: ast.Call, callees: set[str]) -> tuple[bool, bool]:
    """One call's (writes, guards), adding its callee (and `epoch:callee` when it is handed the epoch) to `callees`."""
    name, on_store = _callee(sub)
    if any(isinstance(a, ast.Name) and a.id == "epoch" for a in [*sub.args, *(k.value for k in sub.keywords)]):
        callees.add("epoch:" + name)
    callees.add(name)
    prim = name in PRIMITIVES or on_store or (name in GUARD_CALLS and not on_store and len(sub.args) >= 2)  # (an admission commit, `(epoch, lock, write)`, is a write: its unit must be guarded; git's commit() is not)
    if name == "partial" and sub.args and _ref_name(sub.args[0]) in PRIMITIVES:  # functools.partial(save_zero, ...)
        prim = True
    guard = (name in GUARD_CALLS and not on_store and _commits_under_lock(sub)) or (name in ENTRY_POINTS and any(k.arg == "epoch" for k in sub.keywords))
    return prim, guard


def _is_alias(sub: ast.AST) -> bool:
    return isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Name) and sub.value.id in PRIMITIVES and isinstance(sub.targets[0], ast.Name)


def closed(name: str, facts: dict, seen: frozenset[str]) -> tuple[bool, bool]:
    """A unit's writes, with its same-module callees' (transitively; `seen` cuts a cycle), and its guard: its own, or a same-module callee's
    that it hands its `epoch` to (a caller that passes none, as fold_zero_apply does, is not guarded by its callee)."""
    if name in seen or name not in facts:  # (`seen` is the call path: a cycle ends, a shared helper is judged on every path)
        return False, False
    prim, guard, callees = facts[name]
    path = seen | {name}
    for c in callees:
        if c.startswith("epoch:"):
            cp, cg = closed(c[len("epoch:") :], facts, path)
            prim, guard = prim or cp, guard or cg
        else:
            cp, _ = closed(c, facts, path)
            prim = prim or cp
    return prim, guard


def _ref_name(node: ast.AST) -> str:
    return node.id if isinstance(node, ast.Name) else (node.attr if isinstance(node, ast.Attribute) else "")


def _callee(call: ast.Call) -> tuple[str, bool]:
    """The callee's name, and whether it is a method on a store (a receiver that names a CalStore)."""
    f = call.func
    if isinstance(f, ast.Attribute):
        return f.attr, bool(STORE_RECEIVER.search(ast.unparse(f.value))) and f.attr in STORE_METHODS
    return (f.id if isinstance(f, ast.Name) else ""), False


def unit_defs(tree: ast.Module):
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
