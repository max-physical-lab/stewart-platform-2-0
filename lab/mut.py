"""LAB (never merged). Each planted fault in turn: the text changed in place, the named tests run, the file put back; one line a fault. python lab/mut.py py|rust I-J"""
import subprocess, sys
from pathlib import Path

F, A, D, M, S, B = "control/feasible.py", "host/safety/accel.py", "host/rules/dynamics.py", "host/session/automodes.py", "host/session/simtrial.py", "control/balancer.py"
CORE = "rtcore/crates/sp2-core"
ALL = "test_balance_feasible test_pathlimits test_modectx test_balancer"
PY = [
    ("room for a late tick kept in omega (4 for 2)", F, "omega = left / (2 * Jd[j0] * r0)", "omega = left / (4 * Jd[j0] * r0)", ALL),
    ("omega twice what the budget allows", F, "omega = left / (2 * Jd[j0] * r0)", "omega = left / (Jd[j0] * r0)", ALL),
    ("the rates solved for 4 omega", F, "b = 2 * omega * Jd", "b = 4 * omega * Jd", ALL),
    ("the rate's own term forgotten", F, "left = budget - Hd[j0] * r0**2", "left = budget", ALL),
    ("no refusal when nothing is left", F, "if left <= 0:", "if False:", ALL),
    ("the crank's speed not held off level", F, "/ (2 * Hd), v_max / Jd)", "/ (2 * Hd), np.inf)", ALL),
    ("dw said as 4 omega r", F, "return 2 * self.omega * float(self.rate[0])", "return 4 * self.omega * float(self.rate[0])", ALL),
    ("the two ramps not taken off", A, "V_BALANCE = 2.0 / 0.025 - 2 * math.degrees(0.05)", "V_BALANCE = 2.0 / 0.025", ALL),
    ("one ramp taken off", A, "- 2 * math.degrees(0.05)", "- 1 * math.degrees(0.05)", ALL),
    ("a balance may use the motor's speed", D, "return min(self.crank_speed_max, V_BALANCE)", "return self.crank_speed_max", ALL),
    ("a slow motor not asked", D, "return min(self.crank_speed_max, V_BALANCE)", "return V_BALANCE", ALL),
    ("the served balance bound to the motor's speed", M, "ctx.planner.balance_speed_max", "ctx.planner.crank_speed_max", ALL),
    ("the engine's sweep left at the old speed", CORE + "/tests/tube_region.rs", "[72.2, 49.0]", "[68.7, 52.6]", ALL),
    ("the simulated balance bound to the motor's speed", S, "_planner(p.rig).balance_speed_max", "_planner(p.rig).crank_speed_max", ALL + " test_balance_crank"),
]
RUST = [
    ("the engine's speed rule off", CORE + "/src/engine/limits.rs", "speed: V_G,", "speed: f64::INFINITY,"),
    ("the speed at a step's end not looked at", CORE + "/src/engine/crank_check.rs", "|| at.too_fast(&q, map)", ""),
    ("the board's reading of a step not looked at", CORE + "/src/engine/crank_check.rs", "|| over(&guard_reading(&dq, p.dt, &hist.v_deg_s, hist.dt), A_G)", ""),
]


def main():
    i, j = (int(x) for x in sys.argv[2].split("-"))
    for row in (PY if sys.argv[1] == "py" else RUST)[i:j]:
        name, file, old, new, *tests = row
        p = Path(file)
        kept = p.read_text()
        text = kept
        assert text.count(old) >= 1, (name, old)
        p.write_text(text.replace(old, new, 1))
        try:
            cmd = ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "-m", "not timing", *[f"tests/{t}.py" for t in tests[0].split()]] if tests else ["sh", "tools/rust-test.sh", "-p", "sp2-core", "--test", "tube_region"]
            r = subprocess.run(cmd, capture_output=True, text=True)
        finally:
            p.write_text(kept)
        out = r.stdout + r.stderr
        red = [s.strip()[:150] for s in out.splitlines() if s.startswith("FAILED") or s.rstrip().endswith("... FAILED") or s.startswith("ERROR") or s.startswith("error")]
        print("RED  " if r.returncode else "GREEN", name, f"rc={r.returncode}", *(["  " + x for x in red] or [out[-200:]]), sep="\n   ", flush=True)


main()
