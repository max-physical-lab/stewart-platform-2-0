"""python mut/run.py FAULT...: each fault's patch on the tree, its selected tests, the red ones run once more. -> $OUT/<fault>.json"""
import json, os, pathlib, subprocess, sys, time
out = pathlib.Path(os.environ["OUT"]); sel = os.environ.get("SEL", "sel")
env = {**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk", "PYTHONPATH": "mut", "PYTHONDONTWRITEBYTECODE": "1"}
def tests(args, limit, log):
    log.unlink(missing_ok=True); t = time.time()
    cmd = ["uv", "run", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "mutlog", "-m", "not timing", "-n", "4", "--dist", "worksteal", "--timeout", "60", *(["-x"] if os.environ.get("FEW") else []), *args]
    try: r = subprocess.run(cmd, env={**env, "MUTLOG": str(log)}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=limit); rc, tail = r.returncode, r.stdout[-1500:]
    except subprocess.TimeoutExpired as e: rc, tail = "cut", (e.stdout or b"")[-1500:].decode(errors="replace"); subprocess.run(["pkill", "-9", "-f", "mutlog"])
    rows = [x.split("\t", 1) for x in log.read_text().splitlines()] if log.exists() else []
    return rc, round(time.time() - t, 1), sorted({n for s, n in rows if s == "red"}), len({n for _, n in rows}), tail
for fid in sys.argv[1:]:
    nodes = pathlib.Path(f"mut/{sel}/{fid}.txt")
    got = {"id": fid}
    if fid != "NONE": subprocess.run(["git", "apply", f"mut/patches/{fid}.patch"], check=True)
    if fid.startswith("N"): got["regen"] = subprocess.run(["uv", "run", "python", "-c", "from tests.test_handler_registry import generated\nfor f, x in generated().items(): open(f, 'w').write(x)"], env=env, capture_output=True, text=True).stderr[-500:]
    log = pathlib.Path("/tmp/mutlog.txt")
    rc, secs, red, n, tail = tests([f"@{nodes}"], 270, log)
    got |= {"rc": rc, "secs": secs, "n": n, "red": red}
    if rc not in (0, 1): got["tail"] = tail
    if 0 < len(red) <= 60 and not any("(import)" in x for x in red):
        again = pathlib.Path("/tmp/again.txt"); again.write_text("\n".join(red) + "\n")
        got["again"] = tests([f"@{again}"], 120, log)[2]
    (out / f"{fid}.json").write_text(json.dumps(got))
    subprocess.run(["git", "checkout", "-q", "--", "host", "tests"], check=True)
    print(fid, rc, secs, n, len(red), flush=True)
