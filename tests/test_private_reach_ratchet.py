"""A ratchet on the tests' reaches into private names: an attribute `x._name` on an object other than self or cls, `from m import _name`,
and `setattr`/`delattr` of a `"_name"` (the builtin or monkeypatch's). Dunders do not count. A test that reaches a private name breaks when
that name is renamed, whatever its behaviour: so each reach is paid down, either by going through the public surface, or by making the
name public where it is the unit under test. The counts are exact, as in test_getattr_ratchet: a file above its count fails (a new reach),
one below it fails too (lower the count with the code). Both only go down."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tests/*.py",)  # the AST scan reads every test module (source/affected.py)
ALLOWED: dict[str, int] = {  # file -> its reaches, exact
    "tests/conftest.py": 1,
    "tests/current_geometry.py": 1,
    "tests/test_accel_check.py": 1,
    "tests/test_assets_pair.py": 1,
    "tests/test_balance_cone.py": 1,
    "tests/test_balance_control.py": 2,
    "tests/test_balance_fidelity.py": 1,
    "tests/test_balance_parts.py": 1,
    "tests/test_balance_plant.py": 6,
    "tests/test_balance_sensing.py": 12,
    "tests/test_batch_parity.py": 1,
    "tests/test_cal_provenance.py": 1,
    "tests/test_calcli_writes.py": 3,
    "tests/test_calgeom.py": 1,
    "tests/test_calrecord_emu.py": 2,
    "tests/test_calrecord_marks_emu.py": 1,
    "tests/test_calwrites.py": 1,
    "tests/test_camd.py": 1,
    "tests/test_camkernel.py": 4,
    "tests/test_clearance.py": 2,
    "tests/test_clock_cap.py": 6,
    "tests/test_continuity.py": 4,
    "tests/test_cores.py": 1,
    "tests/test_deflection.py": 2,
    "tests/test_deploy_gate.py": 1,
    "tests/test_emu_stall_deaf.py": 11,
    "tests/test_emuworld.py": 1,
    "tests/test_g474c_admit.py": 1,
    "tests/test_g474c_wire.py": 3,
    "tests/test_geomid.py": 5,
    "tests/test_geomsim.py": 6,
    "tests/test_handler_registry.py": 1,
    "tests/test_host_camera_seed.py": 5,
    "tests/test_host_chatter.py": 1,
    "tests/test_host_disturb.py": 2,
    "tests/test_host_inspect.py": 3,
    "tests/test_host_worker.py": 3,
    "tests/test_ident_boardcal.py": 1,
    "tests/test_ident_hostcalib.py": 1,
    "tests/test_impact_step.py": 4,
    "tests/test_jitcache.py": 4,
    "tests/test_kernwarm.py": 1,
    "tests/test_kfkernel.py": 2,
    "tests/test_lane_demote.py": 1,
    "tests/test_link_hostsafety.py": 10,
    "tests/test_link_live.py": 2,
    "tests/test_link_qok.py": 1,
    "tests/test_link_rtt.py": 7,
    "tests/test_link_safety.py": 5,
    "tests/test_link_write_budget.py": 6,
    "tests/test_linkwatch.py": 1,
    "tests/test_loads.py": 8,
    "tests/test_machine_link_states.py": 1,
    "tests/test_mech_dynamics.py": 1,
    "tests/test_mech_physics.py": 1,
    "tests/test_modectx.py": 1,
    "tests/test_modegate.py": 2,
    "tests/test_multirate.py": 1,
    "tests/test_outer.py": 1,
    "tests/test_paths.py": 1,
    "tests/test_pitch.py": 3,
    "tests/test_reads_pickle.py": 3,
    "tests/test_real_client.py": 1,
    "tests/test_real_companions.py": 3,
    "tests/test_real_drive_guard.py": 1,
    "tests/test_real_emu.py": 1,
    "tests/test_real_fatal_exit.py": 1,
    "tests/test_real_hub_routes.py": 2,
    "tests/test_real_jump_guard.py": 13,
    "tests/test_real_move.py": 1,
    "tests/test_real_safety.py": 5,
    "tests/test_real_scripts.py": 1,
    "tests/test_real_stream.py": 4,
    "tests/test_real_stream_wall_emu.py": 1,
    "tests/test_realbuild_judge.py": 5,
    "tests/test_realmachine_reader.py": 2,
    "tests/test_realport_budget.py": 2,
    "tests/test_realsensor.py": 5,
    "tests/test_realwall.py": 3,
    "tests/test_recover.py": 1,
    "tests/test_relink_swap.py": 12,
    "tests/test_replug.py": 3,
    "tests/test_rezero_reconcile.py": 2,
    "tests/test_rezero_rest.py": 3,
    "tests/test_rig.py": 1,
    "tests/test_safety.py": 1,
    "tests/test_setpoint_kernel.py": 3,
    "tests/test_shadow_feed.py": 3,
    "tests/test_shadow_replay.py": 3,
    "tests/test_skipapply.py": 1,
    "tests/test_skipmonitor.py": 8,
    "tests/test_space_ball.py": 3,
    "tests/test_space_box.py": 2,
    "tests/test_space_box_pivot.py": 2,
    "tests/test_space_broad.py": 1,
    "tests/test_space_climb.py": 1,
    "tests/test_space_ikwalk.py": 4,
    "tests/test_space_prune.py": 1,
    "tests/test_space_tracked_platform.py": 3,
    "tests/test_stepper.py": 2,
    "tests/test_tape.py": 5,
    "tests/test_vision_detect.py": 1,
    "tests/test_vision_sensor.py": 1,
    "tests/test_visioncal.py": 6,
    "tests/test_visiontrim.py": 1,
    "tests/test_visionzero.py": 2,
    "tests/test_web_fk.py": 1,
    "tests/test_web_scene.py": 1,
}


def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def _on_self(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id in ("self", "cls")


def _reaches(tree: ast.AST) -> int:
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _private(node.attr) and not _on_self(node.value):
            n += 1
        elif isinstance(node, ast.ImportFrom):
            n += sum(1 for a in node.names if _private(a.name))
        elif isinstance(node, ast.Call) and len(node.args) >= 2 and not _on_self(node.args[0]):
            callee = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            name = node.args[1]
            if callee in ("setattr", "delattr") and isinstance(name, ast.Constant) and isinstance(name.value, str) and _private(name.value):
                n += 1
    return n


def _counts() -> dict[str, int]:
    out: dict[str, int] = {}
    for p in sorted((ROOT / "tests").rglob("*.py")):
        if {".venv", "node_modules", "__pycache__"} & set(p.parts):
            continue
        rel = p.relative_to(ROOT).as_posix()
        n = _reaches(ast.parse(p.read_text(encoding="utf-8"), rel))
        if n:
            out[rel] = n
    return out


def test_private_reaches_only_go_down():
    counts = _counts()
    more = {f: (n, ALLOWED.get(f, 0)) for f, n in counts.items() if n > ALLOWED.get(f, 0)}
    less = {f: (counts.get(f, 0), n) for f, n in ALLOWED.items() if counts.get(f, 0) < n}
    assert not more, f"new private-name reach from a test (go through the public surface, or make the name public): {more}"
    assert not less, f"lower the counts in ALLOWED to the new counts: {less}"
