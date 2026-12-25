"""One change at a time in the lines that carry the cone's bound (`hand`) or the pose filter's budget (`ops`), each against the core's tests.

    mutants.py list                     every mutant, numbered
    mutants.py run KIND K N             the K-th of N parts of KIND (hand | cone | rest: `ops` in the files the cone's bound is in, and in the others), four at a time, each in a copy of the tree of its own

`ops` stands in for the 234 mutants of origin/review/budget-mutants (REPORT.md), whose list was not kept: every operator below on every line of the
same functions, thinned file by file to the numbers in QUOTA (by a hash, so the choice is the same on every run)."""

import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

SRC = pathlib.Path("rtcore/crates/sp2-core/src")
E = "engine/"
QUOTA = {
    E + "modes.rs": 115,
    E + "limits.rs": 12,
    E + "crank_check.rs": 64,
    E + "region.rs": 19,
    E + "tube.rs": 24,
    "tag_grid.rs": 7,
    E + "tick/stream.rs": 5,
}
FUNCS = {
    E + "modes.rs": "shed follow_with dt_min propose coordinated coordinated_brake brake_scaled stop crank_accel_est traverse_time planned_stop allowances allowed",
    E + "limits.rs": "near_home of_cone",
    E + "crank_check.rs": "step_within brake_with plan_next brake_step straight_stop stop_in_region off_region gentlest too_fast check stop_holds over held_or next_hist blend plan_start",
    E + "region.rs": "coords pose rho nearest gains dist lean_deg cranks",
    E + "tube.rs": "can_stop_at turn_ok chord_holds in_region aim with_map certify enter observe",
    "tag_grid.rs": "a_cap_at filter_spacing_window",
    E + "tick/stream.rs": "take_stream follow_stream note_board",
}
CONSTS = {
    E + "modes.rs": r"^const (AT_TARGET|ACTIVE_EPS|STOPPED_V|STREAM_OMEGA)",
    E + "crank_check.rs": r"^const (SIGMAS|BISECT|PLAN_STEPS|READING_EQUALITY)",
    E + "region.rs": r"^const ",
    E + "tube.rs": r"^(pub )?const (AIM_MM|SAME_MM|TURN_SHARE)",
    E + "limits.rs": r"^pub\(super\) const ",
    "tag_grid.rs": r"^(pub )?const (V_G|A_G|PD_SUBSTEP_S|MARGIN_DEG_S2)|^    \(JUMP",
}
NUM = r"(?<![\w.])(\d+\.\d+(?:e-?\d+)?|\d+e-?\d+)(?![\w.])"
OPS = [
    (r" <= ", " < "), (r" <= ", " > "), (r" < ", " <= "), (r" < ", " >= "), (r" >= ", " > "), (r" >= ", " < "), (r" > ", " >= "), (r" > ", " <= "),
    (r" == ", " != "), (r" != ", " == "), (r" && ", " || "), (r"(?<!=) \|\| ", " && "), (r" \+ ", " - "), (r" - ", " + "), (r" \* ", " / "), (r" / ", " * "),
    (r" \+= ", " -= "), (r" -= ", " += "), (r"\.max\(", ".min("), (r"\.min\(", ".max("), (r"(?<=[ (])!(?=[a-z])", ""), (r"\.abs\(\)", ""), (r"\btrue\b", "false"), (r"\bfalse\b", "true"),
    (NUM, lambda m: f"({m[1]} * 1.1)"), (NUM, lambda m: f"({m[1]} * 0.9)"), (r"\bA_G\b(?!\s*:)", "(1.1 * A_G)"), (r"\bA_G\b(?!\s*:)", "(0.9 * A_G)"),
    (r"self\.limits\.budget", "(1.1 * self.limits.budget)"), (r"self\.limits\.budget", "(0.9 * self.limits.budget)"),
    (r"FILTER_DT_MAX_S\b(?!\s*:)", "(1.1 * FILTER_DT_MAX_S)"), (r"FILTER_DT_MAX_S\b(?!\s*:)", "(0.9 * FILTER_DT_MAX_S)"),
    (r"\bV_G\b(?!\s*:)", "(1.1 * V_G)"), (r"\bV_G\b(?!\s*:)", "(0.9 * V_G)"),
]  # fmt: skip
CC, TB, RG, TG, TR, SW, LV, ST = E + "crank_check.rs", E + "tube.rs", E + "region.rs", "tag_grid.rs", E + "trim.rs", "safety/switch.rs", "safety/level.rs", E + "tick/stream.rs"
HAND = [
    ("AIM_MM 0.75 -> 1.5 mm", TB, "AIM_MM: f64 = E_MM / 2.0", "AIM_MM: f64 = E_MM"),
    ("AIM_MM 0.75 -> 0.9 mm", TB, "AIM_MM: f64 = E_MM / 2.0", "AIM_MM: f64 = 0.6 * E_MM"),
    ("the check's room 1.5 mm, AIM_MM kept", CC, "map(|now| now.max(AIM_MM))", "map(|now| now.max(2.0 * AIM_MM))"),
    ("the room grows from where it stands", CC, "map(|now| now.max(AIM_MM))", "map(|now| now + AIM_MM)"),
    ("curvature 3 % -> 0", RG, "CURVATURE: f64 = 1.03", "CURVATURE: f64 = 1.0"),
    ("curvature 3 % -> 1 %", RG, "CURVATURE: f64 = 1.03", "CURVATURE: f64 = 1.01"),
    ("curvature 3 % -> 2 %", RG, "CURVATURE: f64 = 1.03", "CURVATURE: f64 = 1.02"),
    ("no room check on ticks over 5 ms", CC, "is_none_or(|off| off > room)", "is_none_or(|off| off > room && p.dt <= 5e-3)"),
    ("no room check on ticks over 20 ms", CC, "is_none_or(|off| off > room)", "is_none_or(|off| off > room && p.dt <= 20e-3)"),
    ("no room check on ticks under 1 ms", CC, "is_none_or(|off| off > room)", "is_none_or(|off| off > room && p.dt >= 1e-3)"),
    ("the blends go without the room check", CC, "&blend(&tail, &p.to, mid), &hist, room, map)", "&blend(&tail, &p.to, mid), &hist, None, map)"),
    ("the stop of a long tick is not read", CC, "        at.stop_holds(&q, &dq.map(|d| d / p.dt), p.dt, map)\n", "        (p.dt > 5e-3 || at.stop_holds(&q, &dq.map(|d| d / p.dt), p.dt, map))\n"),
    ("free toward a target 0.75 mm off the cone", TB, "region.dist(target) <= SAME_MM", "region.dist(target) <= self.aim_mm"),
    ("free wherever the target is", TB, "region.dist(target) <= SAME_MM", "region.dist(target) <= f64::INFINITY"),
    ("the distance at 150 mm a radian", RG, "ball_dist_at(x, &self.nearest(x), self.rho())", "ball_dist_at(x, &self.nearest(x), RHO_MM_RAD)"),
    ("the gains at level alone", RG, "std::iter::once((0.0, 0.0)).chain(round)", "std::iter::once((0.0, 0.0)).chain(round.take(0))"),
    ("the gains at the cap alone", RG, "std::iter::once((0.0, 0.0)).chain(round)", "std::iter::once((0.0, 0.0)).chain(round).skip(1)"),
    ("the gains at 4 azimuths", RG, "GAIN_AZIMUTHS: u32 = 24", "GAIN_AZIMUTHS: u32 = 4"),
    ("one step to the cap", RG, "CAP_STEPS: usize = 8", "CAP_STEPS: usize = 1"),
    ("the cap 0.2 deg on", RG, "            if lean <= self.cap_deg {", "            if lean <= self.cap_deg + 0.2 {"),
    ("a speed looked at 2.5 ms ahead", CC, "ahead[axis] += self.v[axis] * FILTER_DT_MAX_S;", "ahead[axis] += 0.1 * self.v[axis] * FILTER_DT_MAX_S;"),
    ("no speed rule in a cone", E + "limits.rs", "speed: V_G", "speed: f64::INFINITY"),
    ("a plan verified at any spacing is this one's", CC, "at_rest || self.plan_dt == h", "at_rest || self.plan_dt > 0.0 || self.plan_dt == h"),
    ("the reading of a step 2 % over", CC, "|| over(&guard_reading(&dq, p.dt, &hist.v_deg_s, hist.dt), A_G)", "|| over(&guard_reading(&dq, p.dt, &hist.v_deg_s, hist.dt), 1.02 * A_G)"),
    ("the stop from the speed before the step", CC, "            at.tgt = at.straight_stop();\n", "            at.tgt = self.straight_stop();\n"),
    ("stays free when the target leaves the cone", TB, "            self.len = 2;\n            self.direct = false;", "            self.len = 2;"),
    ("the chain out of the cone from the filter", TB, "self.pts[0] = region.nearest(x);", "self.pts[0] = *x;"),
    ("the trim ramp twice as hard", LV, "    let a = RAMP_ACC * dt;\n\n", "    let a = 2.0 * RAMP_ACC * dt;\n\n"),
    ("the trim lands without a look at its speed", LV, "land.abs() <= a && (land - v0[i]).abs() <= a", "land.abs() <= RAMP && (land - v0[i]).abs() <= a"),
    ("an older target counts", ST, "|| link_t > expires_at", "|| link_t > expires_at + 0.05"),
]  # fmt: skip


def code_lines(name):
    """The numbers of the lines of FUNCS and CONSTS of file `name` that are code outside its tests."""
    text = (SRC / name).read_text().split("\n")
    end = next((i for i, s in enumerate(text) if s.startswith("#[cfg(test)]")), len(text))
    want, out, i = FUNCS.get(name, "").split(), [], 0
    while i < end:
        s = text[i]
        if name in CONSTS and re.search(CONSTS[name], s):
            out.append(i)
            if s.rstrip().endswith("="):
                out.append(i + 1)
        m = re.match(r"^( *)(?:pub(?:\(super\))? )?(?:const )?fn (\w+)", s)
        if m and m[2] in want:
            j = i
            while text[j] != m[1] + "}":
                out.append(j)
                j += 1
            i = j
        i += 1
    keep = [i for i in sorted(set(out)) if text[i].strip() and not text[i].strip().startswith(("//", "#[", "debug_assert")) and " fn " not in f" {text[i]}"]
    return text, keep


CONE = {CC, TB, RG, E + "limits.rs"}


def ops(files=tuple(QUOTA)):
    out = []
    for name, quota in QUOTA.items():
        if name not in files:
            continue
        text, lines = code_lines(name)
        all_of = []
        for i in lines:
            code = text[i].split(" // ")[0]
            for old, new in OPS:
                for m in re.finditer(old, code):
                    if old == NUM and float(m[1]) == 0.0:
                        continue
                    by = new(m) if callable(new) else new
                    line = code[: m.start()] + by + code[m.end() :]
                    all_of.append((f"{name}:{i + 1} [{m[0].strip()} -> {by.strip() or 'nothing'}] {code.strip()[:90]}", name, i, line))
        all_of.sort(key=lambda m: hashlib.sha1(m[0].encode()).hexdigest())
        out += sorted(all_of[:quota], key=lambda m: m[2])
        print(f"# {name}: {quota} of {len(all_of)}", file=sys.stderr)
    return out


def hand():
    out = []
    for what, name, old, new in HAND:
        text = (SRC / name).read_text()
        assert text.count(old) == 1, (what, text.count(old))
        out.append((what, name, old, new))
    return out


def test(tree, *args):
    env = {**os.environ, "CARGO_TARGET_DIR": str(tree / "target-m"), "CARGO_INCREMENTAL": "1", "CARGO_BUILD_JOBS": "2", "PATH": f"{pathlib.Path.home()}/.cargo/bin:{os.environ['PATH']}"}
    cmd = ["timeout", "-s", "KILL", "240", "cargo", "test", "--locked", "--release", "--manifest-path", str(tree / "rtcore/Cargo.toml"), "-p", "sp2-core", *args]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
    out = r.stdout + r.stderr
    return r.returncode, "test result:" in out or "running " in out, [s.split()[1] for s in out.splitlines() if s.startswith("test ") and s.endswith("FAILED")], out


FIRST = ["--lib"]
THEN = [a for t in ("cone_ball", "tube_region", "region_ends", "trim_ramp", "pose_filter_cranks", "pose_filter_coordinated", "pose_filter_edges") for a in ("--test", t)]


def one(job):
    tree, (what, name, old, new) = job
    path = tree / SRC / name
    was = path.read_text()
    if isinstance(old, int):
        lines = was.split("\n")
        lines[old] = new
        path.write_text("\n".join(lines))
    else:
        path.write_text(was.replace(old, new))
    try:
        for stage in (FIRST, THEN, ["--no-fail-fast"]):
            rc, built, red, out = test(tree, *stage)
            if not built:
                why = next((s for s in out.splitlines() if s.startswith("error")), "?")
                return f"NOT BUILT | {what} | {why[:120]}"
            if rc == 137 or rc == -9:
                return f"killed | {what} | never ends"
            if red and set(red) - {"with_link_time_equal_to_tick_time_the_engine_gives_what_it_gave_before"}:
                return f"killed | {what} | {' '.join(red)[:400]}"
            if rc and not red:
                return f"killed | {what} | rc {rc}"
        return f"SURVIVED | {what} | {' '.join(red)}"
    finally:
        path.write_text(was)


def main():
    if sys.argv[1] == "list":
        for i, m in enumerate(hand() + ops()):
            print(i, m[0])
        return
    kind, k, n = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    todo = [m for i, m in enumerate({"hand": hand, "cone": lambda: ops(CONE), "rest": lambda: ops(set(QUOTA) - CONE)}[kind]()) if i % n == k]
    trees = []
    here = pathlib.Path.cwd()
    for w in range(4):
        tree = pathlib.Path(f"/tmp/cbm-mut{w}")
        shutil.rmtree(tree, ignore_errors=True)
        subprocess.run(["git", "clone", "-q", "--shared", str(here), str(tree)], check=True)
        trees.append(tree)
    with ThreadPoolExecutor(4) as pool:
        for rc, _, red, out in pool.map(lambda tree: test(tree, "--no-run"), trees):
            print(f"built as it stands: rc {rc} {red}{'' if rc == 0 else out[-1500:]}", flush=True)
    free = list(trees)

    def run(m):
        tree = free.pop()
        try:
            said = one((tree, m))
        finally:
            free.append(tree)
        print(said, flush=True)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, todo))


if __name__ == "__main__":
    main()
