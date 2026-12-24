"""LAB. gate.py OUT "SETS" SPACES: which of the engine's two holds (the allowances shared by gains, and the reading taken of the step) keeps the board's reading down."""
import os, subprocess, sys, tempfile
from pathlib import Path
out, sets, spaces = sys.argv[1:4]
C, L = Path("rtcore/crates/sp2-core/src/engine/crank_check.rs"), Path("rtcore/crates/sp2-core/src/engine/limits.rs")
READ = (C, "|| over(&guard_reading(&dq, p.dt, &hist.v_deg_s, hist.dt), A_G)", "")
STOP = (C, "at.stop_holds(&q, &dq.map(|d| d / p.dt), p.dt, map)\n            .then_some(q)", "Some(q)")
GAIN = (L, "        Self {\n            gains,\n            a_max: gains.map(|per_unit| A_G / per_unit),", "        let gains = gains.map(|g| 0.5 * g);\n        Self {\n            gains,\n            a_max: gains.map(|per_unit| A_G / per_unit),")
d = tempfile.mkdtemp()
subprocess.run(f"echo {sets} | tr ' ' '\\n' | xargs -P4 -I{{}} uv run python tsl/gen.py {d} {{}}", shell=True, check=True)
for name, edits in (("as it is", []), ("the step not read", [READ]), ("nothing read", [READ, STOP]), ("gains halved", [GAIN]), ("gains halved and the step not read", [GAIN, READ]), ("gains halved and nothing read", [GAIN, READ, STOP])):
    kept = {p: p.read_text() for p in (C, L)}
    try:
        for p, a, b in edits:
            t = p.read_text(); assert t.count(a) == 1, (name, a); p.write_text(t.replace(a, b))
        f = f"{out}/{name.replace(' ', '-')}.jsonl"
        r = subprocess.run("cargo test --release --locked --manifest-path rtcore/Cargo.toml -p sp2-core --test zz_tsl play_the".split(), env={**os.environ, "TSL_IN": d, "TSL_OUT": f, "TSL_SPACES": spaces, "TSL_TRIM": "0"}, capture_output=True, text=True)
        print("==", name, r.returncode, [x for x in r.stderr.splitlines() if "Compiling sp2-core" in x or x.startswith("error")], flush=True)
        if r.returncode: print(r.stdout[-1500:], r.stderr[-1500:]); continue
        print(subprocess.run(["uv", "run", "python", "tsl/sum.py", f], capture_output=True, text=True).stdout.split("\n")[0], flush=True)
        print("\n".join(x for x in subprocess.run(["uv", "run", "python", "tsl/sum.py", f], capture_output=True, text=True).stdout.split("\n") if x.split(" |")[0] in ("old", "new", "ag", "wild") or x.split(" ")[0] in spaces.split(",")), flush=True)
    finally:
        for p, t in kept.items(): p.write_text(t)
