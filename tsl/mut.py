"""LAB (never merged). mut.py py|rust I-J: each planted fault in turn, the named tests, the file put back."""
import os, subprocess, sys
from pathlib import Path

F, A, D, M, S, B, P = "control/feasible.py", "host/safety/accel.py", "host/rules/dynamics.py", "host/session/automodes.py", "host/session/simtrial.py", "control/balancer.py", "evals/pathlimits.py"
C = "rtcore/crates/sp2-core/src/"
ALL = "test_balance_feasible test_pathlimits test_modectx test_balancer"
PY = [
    ("r0 off the edge's J", F, "r0 = v_max / Jd[j0]", "r0 = v_max / Jd[-1]", ALL),
    ("r0 without J's margin", F, "r0 = v_max / Jd[j0]", "r0 = v_max / J.max(axis=1)[j0]", ALL),
    ("J's margin dropped", F, "        1 + mJ\n", "        1\n", ALL),
    ("H's margin dropped", F, "* (1 + mH)", "* 1", ALL),
    ("the larger of the two rates", F, "rate = np.minimum(", "rate = np.maximum(", ALL),
    ("the rate read at the ring, not one out", F, "self.rho[:-1], self.rate[1:]", "self.rho, self.rate", ALL),
    ("the step's own way not looked at", F, "a_norm + float(self.rate[0]) * h", "a_norm", ALL),
    ("J in radians", F, "q = np.degrees(out)", "q = np.asarray(out)", ALL),
    ("level read off the pose, not the disk", F, "j0 = min(1, RINGS)", "j0 = 0", ALL),
    ("J not accumulated outward", F, "Jd = np.maximum.accumulate(J.max(axis=1))", "Jd = (J.max(axis=1))", ALL),
    ("H's cross term dropped", F, " + hxy**2)", ")", ALL),
    ("H halved", F, "Hd = np.maximum", "Hd = 0.5 * np.maximum", ALL),
    ("a frame of 12.5 ms", A, "2.0 / 0.025", "2.0 / 0.0125", ALL),
    ("the ramps added", A, "2.0 / 0.025 - 2", "2.0 / 0.025 + 2", ALL),
    ("the faster of motor and guard", D, "min(self.crank_speed_max, V_BALANCE)", "max(self.crank_speed_max, V_BALANCE)", ALL),
    ("A_LIM for A_PLAN, served", M, "A_PLAN", "A_LIM", ALL + " test_balance_crank"),
    ("A_LIM for A_PLAN, trial", S, "A_PLAN", "A_LIM", ALL + " test_balance_crank"),
    ("A_LIM for A_PLAN, pathlimits", P, "A_PLAN", "A_LIM", ALL),
    ("motor speed, pathlimits", P, "planner.balance_speed_max", "planner.crank_speed_max", ALL),
    ("the law shaped at level's rate", B, "self.shape(limits.omega, limits.w_cap)", "self.shape(limits.omega, float(limits.rate[0]))", ALL),
    ("the law's rate not cut to the edge", B, "self.limits.rate_at(a_norm, h)", "float(self.limits.rate[0])", ALL),
    ("budget and speed swapped, served", M, "ctx.ik, ctx.base, A_PLAN, ctx.planner.balance_speed_max", "ctx.ik, ctx.base, ctx.planner.balance_speed_max, A_PLAN", ALL),
    ("budget twice, served", M, "ctx.ik, ctx.base, A_PLAN,", "ctx.ik, ctx.base, 2 * A_PLAN,", ALL),
    ("V_BALANCE 5 % up", A, "V_BALANCE = 2.0 / 0.025", "V_BALANCE = 1.05 * 2.0 / 0.025", ALL),
]
RUST = [
    ("V_G: no ramps", C + "tag_grid.rs", "- 2.0 * RAMP) * (180.0", "- 0.0 * RAMP) * (180.0"),
    ("V_G: half", C + "tag_grid.rs", "- 2.0 * RAMP) * (180.0", "- 2.0 * RAMP) * (90.0"),
    ("V_G: 5 % less", C + "tag_grid.rs", "- 2.0 * RAMP) * (180.0", "- 2.0 * RAMP) * (171.0"),
    ("A_G = A_PLAN", C + "tag_grid.rs", "A_LIM - 2.0 * A_TRIM - F32_WORST_DEG_S2 - MARGIN_DEG_S2;", "A_LIM - A_TRIM;"),
    ("RAMP doubled", C + "safety/level.rs", "pub const RAMP: f64 = 0.05;", "pub const RAMP: f64 = 0.1;"),
    ("longest span 20 ms", C + "tag_grid.rs", "FILTER_DT_MAX_S: f64 = 0.025", "FILTER_DT_MAX_S: f64 = 0.020"),
    ("the step not read", C + "engine/crank_check.rs", "|| over(&guard_reading(&dq, p.dt, &hist.v_deg_s, hist.dt), A_G)", ""),
    ("the stop after a step not read", C + "engine/crank_check.rs", "at.stop_holds(&q, &dq.map(|d| d / p.dt), p.dt, map)\n            .then_some(q)", "Some(q)"),
    ("the cone's gains halved", C + "engine/limits.rs", "    pub(super) fn of_cone(gains: [f64; LEGS]) -> Self {\n", "    pub(super) fn of_cone(gains: [f64; LEGS]) -> Self {\n        let gains = gains.map(|g| 0.5 * g);\n"),
    ("jump 2.5 deg", C + "safety/accel.rs", "JUMP_PER_TICK_RAD: f64 = 2.0 *", "JUMP_PER_TICK_RAD: f64 = 2.5 *"),
]


def main():
    i, j = (int(x) for x in sys.argv[2].split("-"))
    py = sys.argv[1] == "py"
    for row in (PY if py else RUST)[i:j]:
        name, file, old, new, *tests = row
        p = Path(file)
        kept = p.read_text()
        assert kept.count(old) >= 1, (name, old)
        n = -1 if old in ("A_PLAN",) else 1
        p.write_text(kept.replace(old, new, n))
        try:
            pt = lambda ts: [*([os.environ["TSL_PY"], "-m"] if "TSL_PY" in os.environ else ["uv", "run"]), "pytest", "-q", "-p", "no:cacheprovider", "-m", "not timing", *[f"tests/{t}.py" for t in ts.split()]]
            cmds = [pt(tests[0])] if py else [["sh", "tools/rust-test.sh", "-p", "sp2-core", "--no-fail-fast"], pt("test_pathlimits")]
            rs = [subprocess.run(c, capture_output=True, text=True) for c in cmds]
        finally:
            p.write_text(kept)
        for r in rs:
            out = r.stdout + r.stderr
            red = [s.strip()[:170] for s in out.splitlines() if s.startswith("FAILED") or s.rstrip().endswith("... FAILED") or s.startswith("ERROR") or s.startswith("error")]
            print("RED  " if r.returncode else "GREEN", name, f"rc={r.returncode}", *(["  " + x for x in red] or [out[-200:]]), sep="\n   ", flush=True)


main()
