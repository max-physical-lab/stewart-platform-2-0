"""PROBE (review of batch 3b). One fault at a time beside the lines the two deletions took out, and the tests that see it. python probes/planted3b.py NAME…"""
import os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
V = {
    "none": None,
    "install": ("host/cal/zerogate.py", "    if installing:\n        return why\n", "    if installing:\n        return None\n"),
    "readiness": ("host/session/modegate.py", "zeros=s.machine.zeros_unverified,", "zeros=None,"),
    "stop": ("host/session/powerverb.py", "        live.stops.check(epoch)  # the final check; from here to the write, no I/O\n", ""),
    "frame": ("host/calrun/zerocheck.py", '"unverified": why is not None,', '"unverified": False,'),
    "wiring": ("ident/wiring_motion.py", "resid <= 6)", "True)"),
}
FILES = """tests/test_1559_enable_motion.py
tests/test_autorecord.py
tests/test_balance_start.py
tests/test_ball_legs.py
tests/test_boardstate.py
tests/test_cal_sync.py
tests/test_calcli_writes.py
tests/test_calib.py
tests/test_caljobs_fit_pure.py
tests/test_caljobs_pure.py
tests/test_caljobs_stop.py
tests/test_caljobs_stop_real_child.py
tests/test_caljobs_stop_report.py
tests/test_calmarks.py
tests/test_calstatus_missing.py
tests/test_camera_replaced.py
tests/test_certify_watch.py
tests/test_client_hub.py
tests/test_deploy_gate.py
tests/test_deploy_info.py
tests/test_deploy_scripts.py
tests/test_drive_gate.py
tests/test_drive_label.py
tests/test_enable_after_stop.py
tests/test_enable_barrier.py
tests/test_geomjudge.py
tests/test_geomjudge_stickers.py
tests/test_hold_hub.py
tests/test_hold_scope.py
tests/test_hold_takeover.py
tests/test_holding.py
tests/test_home_rate_bound.py
tests/test_home_sends_end_with_the_state.py
tests/test_host_cut_motion.py
tests/test_host_switch.py
tests/test_host_worker.py
tests/test_imu_stream.py
tests/test_imu_stream_share.py
tests/test_job_stop_reports.py
tests/test_job_stopped_contract.py
tests/test_judge_lazy.py
tests/test_keeper_winddown.py
tests/test_ladder.py
tests/test_lamp_restore.py
tests/test_lastpose_rest.py
tests/test_legmap_pose.py
tests/test_modegate.py
tests/test_modegate_reads.py
tests/test_modereg.py
tests/test_motor_supply_emu.py
tests/test_move_end_verdict.py
tests/test_move_jobs.py
tests/test_move_save_window.py
tests/test_one_implementation.py
tests/test_platform_enable_command_path.py
tests/test_platform_stop_lock.py
tests/test_power_verb.py
tests/test_powerrules.py
tests/test_r_hold_all_writers.py
tests/test_readiness_push.py
tests/test_readiness_push_faults.py
tests/test_real_camera_fault_emu.py
tests/test_real_live.py
tests/test_real_modes_emu.py
tests/test_real_stop_batch.py
tests/test_real_stop_epoch.py
tests/test_realbuild_companions.py
tests/test_realmodes_plan.py
tests/test_realrecord_short.py
tests/test_rec_handover.py
tests/test_recalibrate.py
tests/test_recalibrate_boot.py
tests/test_recdrive.py
tests/test_recovery_coverage.py
tests/test_recovery_replan.py
tests/test_relink_freeze.py
tests/test_require_on_settle.py
tests/test_rezero.py
tests/test_rotation_alarm.py
tests/test_rtclient_health.py
tests/test_run_replaced.py
tests/test_session_rec.py
tests/test_slipguard.py
tests/test_stop_install_window.py
tests/test_stop_rests.py
tests/test_stop_zero_consistency.py
tests/test_stopnote.py
tests/test_stopnote_busy.py
tests/test_supply_restore_dark_emu.py
tests/test_tiltwatch.py
tests/test_turn_recovery_emu.py
tests/test_turns_proven_gate.py
tests/test_verbs.py
tests/test_visioncal.py
tests/test_visioncal_proof.py
tests/test_visiontrim_session_probe.py
tests/test_wiring_motion.py
tests/test_wiring_motion_emu.py
tests/test_write_path_guard.py
tests/test_zero_lock_hold.py
tests/test_zero_writes_end_the_state.py
tests/test_zerocheck.py
tests/test_zerocheck_write.py
tests/test_zerogate.py
tests/test_zeros_frame_log.py
tests/test_zeros_rewrite.py
tests/test_zeros_turns_proven.py
tests/test_zeroswatch_look.py tests/test_unsafe_sweep.py tests/test_gate_rows.py tests/test_verbs_parity.py tests/test_calwrites.py""".split()
FILES = [f for f in FILES if (ROOT / f).is_file()]
for name in sys.argv[1:]:
    t0, change = time.time(), V[name]
    if change:
        p = ROOT / change[0]
        was = p.read_text()
        assert was.count(change[1]) == 1, (name, was.count(change[1]))
        p.write_text(was.replace(change[1], change[2]))
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-m", "not timing", "-p", "no:cacheprovider", *([] if name == "none" else ["--maxfail=6"]), *FILES],
                       cwd=ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if change:
        p.write_text(was)
    lines = (r.stdout + r.stderr[-800:]).split("\n")
    print(f"== {name} rc {r.returncode} ({time.time() - t0:.0f} s)\n" + "\n".join(x[:260] for x in lines if x.startswith(("FAILED", "ERROR")) or " passed" in x or " failed" in x), flush=True)
