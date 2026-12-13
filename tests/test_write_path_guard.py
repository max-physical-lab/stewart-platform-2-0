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
    "trim",
    "rezero",
    "fold_zero_apply",
    "platform_zero",
    "write_lens",
    "write_host",
    "save_snapshot",
    "persist_zero",  # an injected writer (Engine.persist_zero, the fold's relabel): called through an attribute, so it is named here (#214)
}
STORE_METHODS = {"update", "commit", "begin", "restore"}  # a write only on a store receiver (dict.update is not one)
STORE_RECEIVER = re.compile(r"store|\bs\b|\bst\b|\b_?cs\b|CalStore")  # (`self._cs.restore`: a store held on an attribute, #214)
# the admission: a call to `.commit(` on the Stop admission (a store's commit is a write, not this)
GUARD_CALLS = {"commit"}
# guarded entry points: a call that hands them `epoch=` passes the admission on (each entry point is itself scanned)

EXEMPT = {
    (
        "host/calrun/trimsettle.py",
        "save",
    ): "the Stop's settle write (Settle.save, #254): never refused; the power Stop and the script Stop call it after they released the crank lock",
    (
        "host/calrun/calwrites.py",
        "save_zero",
    ): "the store write of a zero: its callers are trim, zero_from_truth/zero_apply and Settle.save, each under a Stop check, under eng.lock, or (the Stop's settle) after the Stop released the lock",
    (
        "host/calrun/calwrites.py",
        "fold_zero_apply",
    ): "the crank rig's whole-turn fold: no command admits it; it runs on the tick under eng.lock, and its Enable is checked against the Stop count taken at the fold's start (rigfold.fold_zero, round 19 #219), so a Stop during the fold refuses the Enable",
    (
        "host/calrun/caltrim.py",
        "save_snapshot",
    ): "persists the zero in two steps (round 19 #217): the store write runs OUTSIDE the runner lock (through update_with_retry), then a compare-and-publish under it re-publishes if the running zero changed; a Stop's hold waits for the lock, and the write is the zero the machine held at its snapshot, so no Stop check is needed",
    (
        "host/calrun/caltrim.py",
        "update_with_retry",
    ): "the optimistic store write of save_snapshot, called WITHOUT the runner lock (round 19 #217). Known crash window (#232): between this write and the compare-and-publish the file holds the stale zero while host.cal holds the committed one, so a crash there restarts on the stale zero; no test covers it",
    ("host/calrun/caltrim.py", "_drain"): "the caltrim worker's loop: it runs save_snapshot (exempt above), and nothing else",
    (
        "host/calrun/rezero.py",
        "_undo_failed",
    ): "rezero's failure path for a non-Stop failure before its commit: undoes ORIGIN under the caller's lock; reached only from rezero (see rezero), never on a Stop",
    (
        "host/calrun/zerocheck.py",
        "run",
    ): "the zero check, by a still taken after a re-zero: marks the zeros verified; no leg moves and no zero or current is written",
    (
        "host/camera/visioncal.py",
        "measure_tau",
    ): "the vision's tau measurement written into the file (_store_tau): no zero or current moves, so no Stop has anything to void",
    ("host/camera/visioncal.py", "verb"): "the vision's measurement verb (its tau write is _store_tau's): no zero or current moves",
    (
        "host/analysis/imuana.py",
        "save",
    ): "the plate IMU's calibration (its own `imu` section, actor ident:imu, host/cal/calrules.py), written by the offline CLI run by hand: no zero, current or machine state moves",
    (
        "host/analysis/imuana.py",
        "save_identity",
    ): "the plate IMU's identified mount stored as the same `imu` section (actor ident:imu), by imurec calibrate / imuana --identify run by hand: no zero, current or machine state moves",
    (
        "host/analysis/imuana.py",
        "main",
    ): "the offline CLI's entry (python -m host.analysis.imuana --save / --identify): its writers are save and save_identity, above",
    ("host/cal/calfile.py", "record"): "the bring-up tool's own file writer (host/cal/calfile.py, run by hand): not the served machine",
    ("host/cal/calfile.py", "set_section"): "the bring-up tool's own file writer (as record)",
    ("host/tools/calcli.py", "main"): "the operator CLI's dispatch (its writes are the cmd_* functions above)",
    ("host/camera/visioncal.py", "_store_tau"): "writes the vision lag tau into the file: no zero and no current moves, so no Stop voids it",
    ("host/calrun/rezero.py", "_hold"): "rezero's journal hold after an unknown outcome: recovery of a commit already attempted",
    ("host/calrun/reconcile.py", "reconcile"): "the next open settles a journal entry: a recovery, not a command",
    (
        "host/calrun/zerocheck.py",
        "_mark",
    ): "marks zeros as verified by a still the vision already took: no leg moves and no zero or current is written, so a Stop has nothing to void",
    (
        "host/calrun/zerocheck.py",
        "mark_unsafe",
    ): "the slip guard marks the zeros unsafe (#374): only the zeros state (doubted, with its reason and legs) is written, no zero angle or current, and no leg moves; it makes Enable refuse, so a Stop has nothing to void",
    (
        "host/calrun/zerocheck.py",
        "owe",
    ): "a whole turn the plate IMU chose with no camera (#907): Enable is refused at once, then mark_unsafe; no zero angle or current is written and no leg moves, so a Stop has nothing to void",
    (
        "host/calrun/zerostate.py",
        "trust_by_board",
    ): "the board calibration's trust, on the vision thread after the calibrate job (visioncal._run): its one store write is the zeros state (trusted, rev-guarded by Conflict); no leg moves and no zero or current is written, so a Stop has nothing to void",
    (
        "host/tools/zerosmigrate.py",
        "migrate",
    ): "the one-shot migration of the legacy zeros marker (calcli migrate-zeros, run once by deploy): writes only the zeros block, rev-guarded (expect_rev); no zero, current or trim moves, and no served machine runs in this process",
    (
        "host/calrun/boardcal.py",
        "write_lens",
    ): "the lens fit's section, written by the fit job's child process (caljobs): a Stop kills the job (caljobs.stop, from the Stop run), and no zero or current is written",
    ("host/calrun/boardcal.py", "main"): "the board fit's CLI (the child process of caljobs): the same as write_lens, killed by a Stop",
    ("host/calrun/skipwatch.py", "main"): "the baseline fit's CLI (the child process of caljobs): writes the model section only; killed by a Stop",
    ("host/cal/calib.py", "write_host"): "a test-facing host write (the store write it makes is store_write): no host/ caller, six tests call it",
    ("host/cal/calib.py", "store_write"): "the store write helper: its host/ callers are calwrites' trim write and calcurrent's two, each in a guarded writer",
    ("host/cal/calfile.py", "_write"): "the bringup file's store write (a bring-up tool, not the served machine)",
    (
        "host/cal/geomstore.py",
        "write",
    ): "the geometry fit's sections, written by the fit job's child process (geomfit): a Stop kills the job; no zero or current is written",
    (
        "host/tools/calcli.py",
        "cmd_restore",
    ): "the operator CLI, run by hand against a file: no served machine runs in this process, so no Stop admission exists",
    ("host/tools/calcli.py", "cmd_restamp"): "the operator CLI (restamp the geometry): the same as cmd_restore",
    ("host/tools/calcli.py", "cmd_trim_discard"): "the operator CLI (discard trim_pending): the same as cmd_restore",
    (
        "host/calrun/calwrites.py",
        "_roll_back_zero",
    ): "the undo of a trim whose publish was refused (a Stop came during its file write, or the engine's zero moved under the stage): it restores the zero the file held before the command; the refused publish is what the Stop check decided, so no Stop has anything left to void",
    (
        "host/calrun/calcurrent.py",
        "_roll_back_current",
    ): "the undo of a current whose publish a Stop refused: it restores the current_ma the file held before the command; nothing is sent to the G474",
    (
        "host/calrun/calcurrent.py",
        "_publish",
    ): "the one publication of a current (memory and the off G474's CONFIG): reached from write and _trial under the Stop check, and from end_trial under the runner lock",
    (
        "host/calrun/calcurrent.py",
        "end_trial",
    ): "a trial current's end publishes the value the file and the operator already had, only while the G474 is off: nothing moves, so a Stop has nothing to void",
    (
        "host/calrun/calcurrent.py",
        "expire",
    ): "the watch loop's end of an abandoned trial (no command admits it): it releases the drives, which no Stop forbids, and ends the trial (end_trial)",
    (
        "host/calrun/caladopt.py",
        "adopt",
    ): "stores a measurement (the camera's stamp lag, the plate IMU's section): no zero, current or trim of the drives moves and nothing is sent to the machine",
    (
        "host/calrun/rezero.py",
        "_revert_published",
    ): "the undo of a committed re-zero that a Stop voided before its publish: the G474's relabel goes back to the whole turns it read before (nothing moves) and the file's legs return to the base",
    (
        "host/cranklevel/rigfold.py",
        "_persist",
    ): "the whole-turn fold's relabel on its worker (#255): no command admits it; the fold's Stop is the tick's, and the Enable after it is taken under the lock with the Stop count the fold started under (begin_enable(epoch)), so a Stop during the relabel refuses that Enable",
    (
        "host/machine/realmachine.py",
        "set_calib",
    ): "the G474's calibration expectation: calcurrent._publish and calwrites.restore call it, each under its own check; it sends nothing itself (#214: a def named as a primitive is a writer)",
    (
        "host/rules/applied.py",
        "trim",
    ): "the build-time application of the homing offsets to the host (applied.apply at construction): no verb and no Stop reaches it (#214: a def named as a primitive is a writer)",
}


# The machine-checked reason per exemption (tests/guard_proof.py): the kind, and the proof is the AST fact of that kind. An exemption without
# a kind here is PENDING: its reason is still a string, and PENDING may only shrink (a new exemption must come with a proof).
PROVEN = {
    (
        "host/calrun/zerocheck.py",
        "mark_unsafe",
    ): "publish",  # its callers (SlipGuard.consume, owe) set the session's refusal under a lock, then write the marker
    ("host/calrun/zerocheck.py", "owe"): "delegates",  # its one write is mark_unsafe (above)
    ("host/calrun/calwrites.py", "fold_zero_apply"): "delegates",
    ("host/calrun/caltrim.py", "update_with_retry"): "publish",
    (
        "host/calrun/calwrites.py",
        "save_zero",
    ): "publish",  # every caller writes the store outside R and publishes under it (trim, its rollback, Settle.save: #230, #254)
    (
        "host/calrun/trimsettle.py",
        "save",
    ): "delegates",  # the Stop's settle (#254): its only store write is save_zero (proven), which runs outside R; the publish under R is O(1)
    ("host/calrun/caltrim.py", "save_snapshot"): "delegates",
    ("host/calrun/caltrim.py", "_drain"): "delegates",
    ("host/calrun/rezero.py", "_undo_failed"): "guarded",
    ("host/calrun/calwrites.py", "_roll_back_zero"): "guarded",
    ("host/calrun/calcurrent.py", "_roll_back_current"): "guarded",
    ("host/calrun/rezero.py", "_revert_published"): "guarded",
    ("host/calrun/calcurrent.py", "_publish"): "guarded",
    ("host/calrun/calcurrent.py", "end_trial"): "delegates",
    ("host/calrun/calcurrent.py", "expire"): "delegates",
    ("host/calrun/caladopt.py", "adopt"): "sections",
    ("host/camera/visioncal.py", "measure_tau"): "non_machine",
    ("host/camera/visioncal.py", "verb"): "non_machine",
    ("host/camera/visioncal.py", "_store_tau"): "non_machine",
    ("host/tools/calcli.py", "main"): "offline",
    ("host/calrun/boardcal.py", "write_lens"): "offline",
    ("host/calrun/boardcal.py", "main"): "offline",
    ("host/calrun/skipwatch.py", "main"): "offline",
    ("host/analysis/imuana.py", "save"): "offline",
    ("host/analysis/imuana.py", "save_identity"): "offline",
    ("host/analysis/imuana.py", "main"): "offline",
    ("host/tools/calcli.py", "cmd_restore"): "offline",
    ("host/tools/calcli.py", "cmd_restamp"): "offline",
    ("host/tools/calcli.py", "cmd_trim_discard"): "offline",
    ("host/tools/zerosmigrate.py", "migrate"): "offline",
}
PENDING = {  # key: (reason, ((path, unit, token), ...)). The test below confirms each cited unit (a def, or a module constant) exists in its file
    # and contains its token (the call or name the reason relies on); the reason itself is not proven by an AST fact. Units, not line numbers:
    # an insertion above must not turn the guard red. PENDING may only shrink.
    ("host/machine/realmachine.py", "set_calib"): (
        "the G474's calibration expectation (the link's CONFIG check): its callers are calcurrent._publish (proven above) and calwrites.restore (under the runner lock, #525)",
        (
            ("host/machine/realmachine.py", "set_calib", "def set_calib("),
            ("host/calrun/calcurrent.py", "_publish", "m.set_calib(new)"),
            ("host/calrun/calwrites.py", "restore", "m.set_calib(new)"),
        ),
    ),
    ("host/rules/applied.py", "trim"): (
        "the build-time application of the homing offsets to the host (applied.apply at construction): no verb and no Stop reaches it",
        (("host/rules/applied.py", "trim", "def trim("), ("host/rules/applied.py", "trim", "host.cal = self.zero.copy()")),
    ),
    ("host/cranklevel/rigfold.py", "_persist"): (
        "the fold's worker (fold_zero starts it on the tick, #255): it calls the injected persist_zero (a writer by name) and then begin_enable under the lock with the fold's start epoch",
        (("host/cranklevel/rigfold.py", "_persist", "def _persist("), ("host/cranklevel/rigfold.py", "_persist", "eng.persist_zero(eng")),
    ),
    ("host/calrun/zerostate.py", "trust_by_board"): (
        "the board calibration's trust, on the vision thread after the calibrate job (visioncal._run): its one store write is the zeros state (trusted, rev-guarded by Conflict); no leg moves and no zero or current is written, so a Stop has nothing to void",
        (
            ("host/camera/visioncal.py", "_run", "zerostate.trust_by_board(self)"),
            ("host/calrun/zerostate.py", "trust_by_board", "store.update("),
        ),
    ),
    ("host/calrun/zerocheck.py", "run"): (
        "runs on the vision thread (visioncal.py:236), moves no leg; its only store write is _mark",
        (("host/camera/visioncal.py", "_run", "zerocheck.run(self)"), ("host/calrun/zerocheck.py", "run", "_mark(store")),
    ),
    ("host/calrun/zerocheck.py", "_mark"): (
        "writes only the zeros' verified marker (doc['zeros'] only), rev-guarded by Conflict; no zero or current key",
        (("host/calrun/zerocheck.py", "_mark", "raise Conflict("), ("host/calrun/zerocheck.py", "_mark", "store.update(")),
    ),
    ("host/calrun/rezero.py", "_hold"): (
        "journal hold after an unknown outcome: reached from rezero (rezero.py:246) and from reconcile at startup (rezero.py:462)",
        (
            ("host/calrun/rezero.py", "rezero", "_hold(m, store"),
            ("host/calrun/reconcile.py", "reconcile", "_hold(machine, store"),
            ("host/served/realsession.py", "open", "reconcile.reconcile("),
        ),
    ),
    ("host/calrun/reconcile.py", "reconcile"): (
        "startup recovery: realsession.py:112 runs it before anything else may move the machine",
        (("host/served/realsession.py", "open", "reconcile.reconcile("),),
    ),
    ("host/cal/calfile.py", "record"): (
        "bring-up writer: no host/ call of record or set_section (grep), run by hand",
        (("host/cal/calfile.py", "record", "def record("), ("host/cal/calfile.py", "record", "self._write(")),
    ),
    ("host/cal/calfile.py", "set_section"): (
        "bring-up writer: no host/ call (grep), run by hand",
        (("host/cal/calfile.py", "set_section", "def set_section("), ("host/cal/calfile.py", "set_section", "self._write(")),
    ),
    ("host/cal/calfile.py", "_write"): (
        "the bring-up file's store path, reached only from record and set_section",
        (
            ("host/cal/calfile.py", "_write", "def _write("),
            ("host/cal/calfile.py", "record", "self._write("),
            ("host/cal/calfile.py", "set_section", "self._write("),
        ),
    ),
    ("host/cal/calib.py", "store_write"): (
        "the store helper: its host/ callers are calwrites' three store writes",
        (
            ("host/calrun/calwrites.py", "save_zero", "calibio.store_write("),
            ("host/calrun/calcurrent.py", "write", "calibio.store_write("),
            ("host/calrun/calcurrent.py", "_roll_back_current", "calibio.store_write("),
        ),
    ),
    ("host/cal/calib.py", "write_host"): (
        "no host/ caller: a test-facing host write (store_write under the hood); its callers are the tests named here",
        (
            ("tests/test_calstore.py", "test_guarded_conflict_names_the_writer", "calib.write_host("),
            ("tests/test_calgeom.py", "test_a_writer_with_no_rig_drops_the_stamp", "calib.write_host("),
        ),
    ),
    ("host/cal/geomstore.py", "write"): (
        "written by the geometry fit's child process (caljobs FIT_MODULE), which a Stop kills",
        (("host/cal/geomfit.py", "main", 'f"geometric identification'), ("host/calrun/caljobs.py", "FIT_MODULE", "host.cal.geomfit")),
    ),
}


def test_every_exemption_has_a_machine_checked_reason_or_is_pending():
    """A PROVEN exemption must hold its kind's AST fact (tests/guard_proof.py); a PENDING one is a ratchet: it may not be silently proven
    under a new name, and no new exemption may be added without a kind. An exemption in neither set fails."""
    import guard_proof as gp

    found = writers_by_unit()
    guarded, writers = {k for k, v in found.items() if v}, set(found)
    done: set[tuple[str, str]] = set()
    for key, kind in PROVEN.items():
        assert key in EXEMPT, f"{key} is proven but not exempt"
        assert gp.proven(kind, *key, guarded, done, writers), f"{key}: the {kind} proof does not hold"
        done.add(key)
    assert set(EXEMPT) == set(PROVEN) | set(PENDING), f"exempt without a proof or a pending entry: {sorted(set(EXEMPT) - set(PROVEN) - set(PENDING))}"
    for key, (reason, refs) in PENDING.items():
        assert not any(
            gp.proven(k, *key, guarded, done, writers) for k in ("locked", "guarded", "offline", "publish", "delegates", "non_machine", "sections")
        ), f"{key} now has a proof: move it from PENDING to PROVEN"
        assert reason and refs, f"{key}: a pending entry needs a reason and at least one cited check"
        for path, unit, token in refs:
            assert any(token in src for src in unit_sources(path, unit)), f"{key}: {path} {unit} does not contain {token!r} (the call or name the reason cites)"


def writers_by_unit() -> dict[tuple[str, str], bool]:
    """{(file, function): guarded} for every unit (top-level function or method) that writes, closed over its same-module helpers. An
    `epoch=` hand-off to a callee in another module guards only when that callee is itself guarded somewhere (a fixpoint over the names)."""
    guarded_names: frozenset[str] = frozenset()
    found: dict[tuple[str, str], bool] = {}
    for _ in range(4):
        found = {}
        for rel in SCANNED:
            units = {n.name: n for n in unit_defs(ast.parse((ROOT / rel).read_text()))}
            facts = {name: direct(node) for name, node in units.items()}
            for name in units:
                prim, guard = closed(name, facts, frozenset(), guarded_names)
                if prim or name in PRIMITIVES:  # (a unit that IS a primitive writes by definition, whatever its body calls: caltrim.trim, #214)
                    found[(rel, name)] = guard
        names = frozenset(n for (_, n), g in found.items() if g)
        if names == guarded_names:
            break
        guarded_names = names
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
    """One call's (writes, guards), adding its callee (and `epoch:callee` when it is handed the epoch) to `callees`. Only a commit under a
    lock guards; an `epoch=` keyword alone does not (closed() credits it only when the callee it names is itself guarded)."""
    name, on_store = _callee(sub)
    if _passes_epoch(sub):
        callees.add("epoch:" + name)
    callees.add(name)
    return _writes(sub, name, on_store), _guards(sub, name, on_store)


def _passes_epoch(sub: ast.Call) -> bool:
    return any(isinstance(a, ast.Name) and a.id == "epoch" for a in [*sub.args, *(k.value for k in sub.keywords)])


def _writes(sub: ast.Call, name: str, on_store: bool) -> bool:
    """A primitive, a store write, an admission commit (`(epoch, lock, write)`: its unit must be guarded; git's commit() is not), or a
    partial of a primitive (functools.partial(save_zero, ...))."""
    return name in PRIMITIVES or on_store or _admission_commit(sub, name, on_store) or _partial_of_primitive(sub, name)


def _admission_commit(sub: ast.Call, name: str, on_store: bool) -> bool:
    return name in GUARD_CALLS and not on_store and len(sub.args) >= 2


def _partial_of_primitive(sub: ast.Call, name: str) -> bool:
    return name == "partial" and bool(sub.args) and _ref_name(sub.args[0]) in PRIMITIVES


def _guards(sub: ast.Call, name: str, on_store: bool) -> bool:
    return name in GUARD_CALLS and not on_store and _commits_under_lock(sub)


def _is_alias(sub: ast.AST) -> bool:
    return isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Name) and sub.value.id in PRIMITIVES and isinstance(sub.targets[0], ast.Name)


def closed(name: str, facts: dict, seen: frozenset[str], guarded_names: frozenset[str] = frozenset()) -> tuple[bool, bool]:
    """A unit's writes, with its same-module callees' (transitively; `seen` cuts a cycle), and its guard: its own, or a callee's that it hands
    its `epoch` to. A callee in this module is judged by its own guard; one in another module counts only by name, when it is guarded
    (`guarded_names`); a caller that passes no epoch is not guarded by its callee."""
    if name in seen or name not in facts:  # (`seen` is the call path: a cycle ends, a shared helper is judged on every path)
        return False, False
    prim, guard, callees = facts[name]
    path = seen | {name}
    for c in callees:
        if c.startswith("epoch:"):
            callee = c[len("epoch:") :]
            cp, cg = closed(callee, facts, path, guarded_names)
            prim, guard = prim or cp, guard or cg or (callee not in facts and callee in guarded_names)
        else:
            cp, _ = closed(c, facts, path, guarded_names)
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


def unit_sources(path: str, unit: str) -> list[str]:
    """The source of each unit named `unit` in `path`: a top-level function or class method (unit_defs), or a top-level assignment to that
    name (a module constant). Empty when the file has no such unit, which the caller reports as a failure."""
    src = (ROOT / path).read_text()
    tree = ast.parse(src)
    segments = [ast.get_source_segment(src, n) or "" for n in unit_defs(tree) if n.name == unit]
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == unit for t in node.targets):
            segments.append(ast.get_source_segment(src, node) or "")
    return segments


def test_every_writer_goes_through_the_admission_helper_or_says_why_not():
    found = writers_by_unit()
    unguarded = {k for k, guarded in found.items() if not guarded}
    assert unguarded == set(EXEMPT), (
        f"unguarded writers not exempt: {sorted(unguarded - set(EXEMPT))}; exemptions that no longer apply: {sorted(set(EXEMPT) - unguarded)}"
    )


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
    found = writers_by_unit()
    assert found[("host/calrun/calwrites.py", "crank_write")] is True
    assert found[("host/calrun/calwrites.py", "restore")] is True
