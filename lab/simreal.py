"""LAB. The ball tests of the REAL runs on the served emulated machine (host, daemon, the board's firmware), each tape read by lab/realread.py, as REAL's are.
python lab/simreal.py HUBSEED TEST:SEED,... [--ball SPEC] [--scale 1] -o FILE.jsonl      one hub, a tape a test; the tape is read and thrown away
What the machine is: LAB_NOISE (px), LAB_LAT (s), LAB_STAMP (s), LAB_LEVEL (deg x,y), LAB_SERVO (kp,kv,td shares) and --ball (hw/ballsample.py)"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.agentbench.hub import Hub
from evals.servedbalance import build_daemon, free_port, told
from host.base.rigdata import PARK_POSE
from host.safety.ladder import loop_health
from host.served.runbundle import tape_file
from host.tapes import tape
from host.tapes.runlog import RunLog


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("hub", type=int)
    ap.add_argument("tests")
    ap.add_argument("--ball", default="tennis")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("-o", required=True)
    a = ap.parse_args()
    build_daemon()
    start, out = time.time(), open(a.o, "a")
    os.environ["LAB_PLAYLOG"] = str(Path(a.o).with_suffix(f".play{a.hub}"))
    lab = {k: v for k, v in os.environ.items() if k.startswith("LAB_")}
    with Hub(free_port(), a.scale, ("--truth-ball", a.ball)) as hub:
        told(hub, "power", "enable")
        # nobody holds the plate until the first test begins: it lies level in truth, as it does when a person puts the ball on it, or the ball rolls off
        off = [float(v) for v in os.environ.get("LAB_LEVEL", "0,0").split(",")]
        told(hub, "move", "--target", ",".join(f"{v:g}" for v in (*PARK_POSE[:3], PARK_POSE[3] - off[0], PARK_POSE[4] - off[1], PARK_POSE[5])))
        for one in a.tests.split(","):
            test, seed = one.split(":")
            name = f"sim{a.hub}-{test}-{seed}"
            row = {"tape": name, "test": test, "seed": int(seed), "hub": a.hub, "ball": a.ball, "lab": lab, "at": round(time.time() - start)}
            try:
                told(hub, "sim", "place", "xy=0,0")
                said = hub.cli("mode", "balance", "--test", test, "--seed", seed, "--record", name, timeout=400)
                row["err"] = said.get("error")
                file = tape_file(name, hub.state_dir / "tapes")
                loop = loop_health((RunLog.read_tape(file)[1].end or {}).get("loop"), "emu").get("loop") or {}
                row["late"] = not loop.get("valid", False)
                row["late_pct"] = round(100 * loop["overruns"] / loop["ticks"], 3) if loop else None
                part = Path(a.o).with_suffix(f".{name}.part")
                r = subprocess.run([sys.executable, "lab/realread.py", "-o", str(part), str(file)], capture_output=True, text=True, env={**os.environ, "SP2_STATE_DIR": str(hub.state_dir)}, timeout=300)
                got = part.read_text() if part.exists() else ""
                row |= json.loads(got) if got.strip() else {"error": r.stderr[-1500:]}
                row["tape"] = name
                part.unlink(missing_ok=True)
                kit = subprocess.run([sys.executable, "lab/realkit.py", "-o", str(Path(a.o).parent / "kit"), str(file)], capture_output=True, text=True, env={**os.environ, "SP2_STATE_DIR": str(hub.state_dir)}, timeout=300)
                row["kit"] = kit.returncode == 0 or kit.stderr[-600:]
            except (RuntimeError, TimeoutError, OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
                row["error"] = f"{type(e).__name__}: {e}"[:600]
            out.write(json.dumps(row, default=float) + "\n")
            out.flush()
            print(name, row.get("ok"), row.get("said"), row.get("late"), (row.get("error") or "")[-300:], flush=True)


if __name__ == "__main__":
    main()
