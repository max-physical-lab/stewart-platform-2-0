"""Review harness (not for main): plants one fault at a time and says which test catches it. `mutants.py OUT.jsonl NAME...` (from a clean checkout)."""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

os.environ["SP2_NO_JOBDESK"] = "cloud session: no jobdesk"
UNIT = """test_balance_feasible test_balancer test_modectx test_pathlimits test_loopmargin test_command_age test_balance_ending test_realmodes
test_balance_control test_balance_crank test_balance_target test_pointplan test_ballplay test_rtclient_cone test_stream_hold test_trialmeter
test_run_replaced test_balance_plant test_balance_envelope test_balance_start""".split()
EMU = "test_stop_rests test_balance_ending_emu test_command_age_emu test_balltest_emu test_real_camera_fault_emu test_real_modes_emu".split()
RUST = "rust"
M: dict[str, tuple[str, str, str, str]] = {
    "none": ("control/balancer.py", "def overrides(text: str)", "def overrides(text: str)", ""),
    "auto_motor_speed": ("host/session/automodes.py", "ctx.planner.balance_speed_max", "ctx.planner.crank_speed_max", ""),
    "auto_budget_20pc_more": ("host/session/automodes.py", "ctx.ik, ctx.base, A_PLAN,", "ctx.ik, ctx.base, 1.2 * A_PLAN,", ""),
    "sim_motor_speed": ("host/session/simtrial.py", "_planner(p.rig).balance_speed_max", "_planner(p.rig).crank_speed_max", ""),
    "sim_budget_20pc_more": ("host/session/simtrial.py", "base, A_PLAN, _planner", "base, 1.2 * A_PLAN, _planner", ""),
    "eval_motor_speed": ("evals/pathlimits.py", "A_PLAN, planner.balance_speed_max", "A_PLAN, planner.crank_speed_max", ""),
    "speed_max_for_min": ("host/rules/dynamics.py", "return min(self.crank_speed_max, V_BALANCE)", "return max(self.crank_speed_max, V_BALANCE)", ""),
    "v_without_ramps": ("host/safety/accel.py", "V_BALANCE = 2.0 / 0.025 - 2 * math.degrees(0.05)", "V_BALANCE = 2.0 / 0.025", ""),
    "omega_twice": ("control/feasible.py", "omega = left / (2 * Jd[j0] * r0)", "omega = left / (Jd[j0] * r0)", ""),
    "omega_old_reserve": ("control/feasible.py", "omega = left / (2 * Jd[j0] * r0)", "omega = left / (4 * Jd[j0] * r0)", ""),
    "no_speed_refusal": ("control/feasible.py", "if left <= 0:", "if False:", ""),
    "edge_as_level": ("control/feasible.py", "rate = np.minimum(", "rate = np.full(len(Jd), r0) + 0 * np.minimum(", ""),
    "rate_no_ring_out": ("control/feasible.py", "self.rho[:-1], self.rate[1:]", "self.rho, self.rate", ""),
    "x1_unbound_from_a": ("control/balancer.py", "self.x1 - self.a, r / self.omega", "self.x1 - self.a, 1e12", ""),
    "stall_step_whole": ("control/balancer.py", "h = min(dt, 1 / self.omega)", "h = dt", ""),
    "stall_not_split": ("control/balancer.py", "rate * min(h, self.h_prev)", "rate * h", ""),
    "lost_ball_full_rate": ("control/balancer.py", "self._rest(est), min(self.w_level, r))", "self._rest(est), r)", ""),
    "coast_ignores_shaper": ("control/balancer.py", "self.lag + 1 / self.omega\n        v = est", "self.lag\n        v = est", ""),
    "unknown_ctl_dropped": ("control/balancer.py", "        if k not in TUNABLE + KF_TUNABLE:\n            raise ValueError(", "        if k not in TUNABLE + KF_TUNABLE:\n            continue\n            raise ValueError(", ""),
    "cone_not_sent": ("host/served/rtrun.py", "mode.cone if isinstance(mode, Coned) else None", "None", ""),
    "cone_not_built": ("host/session/automodes.py", "cone=ctx.certified,", "cone=None,", ""),
    "margin_of_old_law": ("host/session/modes.py", "loop_margin(law.K, law.omega, law.lag)", "loop_margin(law.K, 18.366, law.lag)", ""),
    "margin_kept_wrong": ("host/session/automodes.py", "loop_margin(law.K, law.omega, law.lag)", "loop_margin(law.K, 18.366, law.lag)", ""),
    "age_never_judged": ("host/served/cmdage.py", "snap.aim_age_ms <= margin.max_command_age_s * 1e3", "snap.aim_age_ms <= 1e9", ""),
    "ttl_half_second": ("host/served/rtrun.py", "8192, 200.0, 0.05", "8192, 200.0, 0.5", ""),
    "hold_not_told": ("host/served/rtrun.py", "        elif send_hold:\n            self._tell_hold(client)", "        elif send_hold:\n            pass", ""),
    "hold_at_once_at_end": ("host/served/realhold.py", "    if not isinstance(m, Balance) or not (m.ending", "    if True or not isinstance(m, Balance) or not (m.ending", ""),
    "camera_dead_goes_on": ("host/served/realsensor.py", "            runner.host.mode = stop_mode(runner.host)", "            pass", ""),
    "r_too_fast_off": ("rtcore/crates/sp2-core/src/engine/crank_check.rs", ".any(|&t| t > self.limits.speed * FILTER_DT_MAX_S)", ".any(|&t| t > 1e9)", RUST),
    "r_too_fast_net": ("rtcore/crates/sp2-core/src/engine/crank_check.rs", "*sum += (a - b).abs();", "*sum += a - b;", RUST),
    "r_v_without_ramps": ("rtcore/crates/sp2-core/src/tag_grid.rs", "(JUMP_PER_TICK_RAD / FILTER_DT_MAX_S - 2.0 * RAMP)", "(JUMP_PER_TICK_RAD / FILTER_DT_MAX_S + 0.0 * RAMP)", RUST),
    "r_expiry_goes_on": ("rtcore/crates/sp2-core/src/engine/tick/stream.rs", "            return self.brake_pose_stream();\n", "", RUST),
    "r_region_never_brakes": ("rtcore/crates/sp2-core/src/engine/tube.rs", "        stops_at(&next, dt, inside)\n            .map(|_| *target)", "        Some(*target)", RUST),
}  # fmt: skip


def sh(*cmd: str, timeout: float = 400.0) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        return 124, str(e.stdout or "")[-2000:]


def tests(names: list[str]) -> tuple[int, list[str], str]:
    files = [f"tests/{n}.py" for n in names if pathlib.Path(f"tests/{n}.py").is_file()]
    rc, out = sh("uv", "run", "pytest", "-q", "-n", "4", "--dist", "loadfile", "--maxfail=5", "-p", "no:cacheprovider", "-m", "not timing", *files)
    red = [ln[:260] for ln in out.splitlines() if ln.startswith(("FAILED", "ERROR"))]
    return rc, red, out[-600:]


def main() -> None:
    out = pathlib.Path(sys.argv[1])
    for name in sys.argv[2:]:
        name, _, tier = name.partition("+")
        file, old, new, kind = M[name]
        p = pathlib.Path(file)
        text = p.read_text()
        assert text.count(old) == 1, (name, text.count(old))
        t0, row = time.monotonic(), {"fault": name, "tier": tier or "unit"}
        p.write_text(text.replace(old, new))
        try:
            if kind == RUST:
                rc, log = sh("sh", "tools/rust-test.sh", "-p", "sp2-core")
                red = [ln[:200] for ln in log.splitlines() if ln.startswith("test ") and "FAILED" in ln]
                tail = log[-900:]
            else:
                rc, red, tail = tests(os.environ["TESTS"].split() if "TESTS" in os.environ else EMU if tier == "emu" else UNIT)
        finally:
            p.write_text(text)
        row |= {"rc": rc, "red": red, "tail": tail if rc else "", "secs": round(time.monotonic() - t0, 1)}
        with out.open("a") as f:
            f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()
