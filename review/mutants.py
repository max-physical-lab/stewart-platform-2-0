"""One change at a time in the cone's bound and the trim's ramp, each against the core's tests: which ones the tests see."""
import pathlib, subprocess, sys, os
R = pathlib.Path("rtcore/crates/sp2-core/src")
CC, TB, LV, TR, SW, RG = (R / p for p in ("engine/crank_check.rs", "engine/tube.rs", "safety/level.rs", "engine/trim.rs", "safety/switch.rs", "engine/region.rs"))
M = [
    ("no room for the curvature", RG, "CURVATURE: f64 = 1.03", "CURVATURE: f64 = 1.0"),
    ("room for the curvature 10 %", RG, "CURVATURE: f64 = 1.03", "CURVATURE: f64 = 1.1"),
    ("the straight stop at 0.9 of the budget", CC, "crank_accel_est(&self.v) / self.limits.budget", "crank_accel_est(&self.v) / (0.9 * self.limits.budget)"),
    ("the straight stop at 1.1 of the budget", CC, "crank_accel_est(&self.v) / self.limits.budget", "crank_accel_est(&self.v) / (1.1 * self.limits.budget)"),
    ("room is AIM_MM only", CC, "map(|now| now.max(AIM_MM))", "map(|_| AIM_MM)"),
    ("room 1.1 AIM_MM", CC, "map(|now| now.max(AIM_MM))", "map(|now| now.max(1.1 * AIM_MM))"),
    ("a step is never refused for the room", CC, "is_none_or(|off| off > room)", "is_none_or(|off| off > 1e9 * room)"),
    ("the step's stop is the one at the target", CC, "            at.tgt = at.straight_stop();\n", ""),
    ("the plan after a step is the one at the target", CC, "plan = plan.map(|(_, h)| (self.straight_stop(), h));", "plan = plan.map(|(t, h)| (t, h));"),
    ("the fallback stays in a region", CC, "fallback.filter(|_| straight.is_none())", "fallback.filter(|_| true)"),
    ("the tail is the kept plan", CC, "straight.or_else(|| self.plan_start())", "self.plan_start()"),
    ("the stop ends 10 % short", CC, "self.x[i] + 0.5 * lasts * self.v[i]", "self.x[i] + 0.45 * lasts * self.v[i]"),
    ("the stop ends 10 % on", CC, "self.x[i] + 0.5 * lasts * self.v[i]", "self.x[i] + 0.55 * lasts * self.v[i]"),
    ("only where it stands counts", CC, ".max(map.off_region(&self.straight_stop())?)", ".max(0.0)"),
    ("only where it stops counts", CC, "map.off_region(&self.x)?\n", "map.off_region(&self.x)?.min(0.0)\n"),
    ("free wherever the cone is in force", TB, "free: self.direct,", "free: self.in_force,"),
    ("enters without its stop inside", TB, "near(&f.x) && near(&f.straight_stop())", "near(&f.x)"),
    ("enters without standing inside", TB, "near(&f.x) && near(&f.straight_stop())", "near(&f.straight_stop())"),
    ("asked again on every tick", TB, "(self.direct || near", "(near"),
    ("the age is not the newest target's", TB, "            self.aimed_rx_s = rx_s;\n            self.direct = true;", "            self.direct = true;"),
    ("lands at any speed", LV, "land.abs() <= a && (land - v0[i]).abs() <= a", "(land - v0[i]).abs() <= a"),
    ("lands from any speed", LV, "land.abs() <= a && (land - v0[i]).abs() <= a", "land.abs() <= a"),
    ("lands at 1.1 a", LV, "land.abs() <= a &&", "land.abs() <= 1.1 * a &&"),
    ("the landing speed is forgotten", LV, "= (w[i], land)", "= (w[i], 0.0)"),
    ("none while it still moves", LV, "out.iter().chain(&v1)", "out.iter()"),
    ("brakes a step late", LV, ".sqrt() - a).clamp", ".sqrt()).clamp"),
    ("trim: four periods at most", TR, "raw.clamp(0.0, FILTER_DT_MAX_S)", "raw.clamp(0.0, 4.0 / self.rate_hz)"),
    ("trim: any time", TR, "raw.clamp(0.0, FILTER_DT_MAX_S)", "raw.clamp(0.0, 4.0 * FILTER_DT_MAX_S)"),
    ("switch: four periods at most", SW, "(t - prev_t).clamp(0.0, FILTER_DT_MAX_S)", "(t - prev_t).clamp(0.0, 4.0 / safe_rate)"),
    ("switch: any time", SW, "(t - prev_t).clamp(0.0, FILTER_DT_MAX_S)", "(t - prev_t).clamp(0.0, 4.0 * FILTER_DT_MAX_S)"),
    ("the unverified step goes to the target", CC, "self.stop_in_region(raw).unwrap_or(p.tgt)", "p.tgt"),
    ("the unverified brake goes to the target", CC, "self.stop_in_region(raw).unwrap_or(self.tgt)", "self.tgt"),
    ("off the region, 1.1 times", RG, "self.free.then(|| self.region.dist(coords))", "self.free.then(|| 1.1 * self.region.dist(coords))"),
]
k, n = int(sys.argv[1]), int(sys.argv[2])
for at, (what, path, old, new) in enumerate(M):
    if at % n != k:
        continue
    was = path.read_text()
    assert was.count(old) == 1, (what, was.count(old))
    path.write_text(was.replace(old, new))
    r = subprocess.run(["sh", "tools/rust-test.sh", "--release", "-p", "sp2-core", "--no-fail-fast"], capture_output=True, text=True)
    path.write_text(was)
    out = r.stdout + r.stderr
    red = [l.split()[1] for l in out.splitlines() if l.startswith("test ") and l.endswith("FAILED")]
    built = "test result:" in out
    print(f"{'NOT BUILT' if not built else 'killed' if red else 'SURVIVED'} | {what} | rc {r.returncode} | {' '.join(red)}", flush=True)
    if not built:
        print(out[-1500:], flush=True)
