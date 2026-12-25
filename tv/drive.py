"""Throw-away (test-value study): one cloud line. drive.py ROUND K SECONDS: takes the K-th list of units of tv/rounds/ROUND.json, runs
four pytest processes at a time until SECONDS are over, and writes $OUT/res.jsonl.gz (each result with its file) and $OUT/sum."""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
T0 = float(os.environ.get("TV_T0", time.time()))


def main():
    name, k, seconds = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
    out = Path(os.environ["OUT"])
    round_ = json.loads(gzip.open(ROOT / f"tv/rounds/{name}.json.gz").read())
    units = round_["lines"][k]
    jobs = int(os.environ.get("TV_JOBS", round_.get("jobs", 4)))
    site = subprocess.run([sys.executable, "-c", "import site; print(site.getsitepackages()[0])"], capture_output=True, text=True, check=True).stdout.strip()
    shutil.copy(ROOT / "tv/tv_hook.py", f"{site}/tv_hook.py")
    Path(site, "tv_hook.pth").write_text("import tv_hook\n")
    end = T0 + seconds
    running, results, log = [], [], []
    faults = str(ROOT / "tv/faults.json")
    todo = list(enumerate(units))
    while todo or running:
        while todo and len(running) < jobs:
            n, u = todo.pop(0)
            if time.time() > end - 5:
                results.append({"file": u["file"], "n": n, "undone": True})
                continue
            d = Path(tempfile.mkdtemp(prefix="tv-", dir="/tmp")).resolve()
            (d / "job").write_text(json.dumps(u["job"]))
            (d / "work").mkdir()
            env = os.environ | {
                "TV_ROOT": str(ROOT) + "/", "TV_JOB": str(d / "job"), "TV_OUT": str(d / "out"), "TV_WORK": str(d / "work"), "TV_DEADLINE": str(end),
                "TV_FAULTS": faults, "PYTEST_DEBUG_TEMPROOT": str(d / "work"), "SP2_NO_JUNIT": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "SP2_NO_JOBDESK": "cloud session: no jobdesk", "PYTHONPATH": str(ROOT / "tv"),
            }
            if u.get("fault"):  # in from the first import on
                srcs = {}
                for e in json.loads(Path(faults).read_text())[u["fault"]]["edits"]:
                    s = srcs.get(e["file"]) or (ROOT / e["file"]).read_text()
                    srcs[e["file"]] = s[: e["a"]] + e["new"] + s[e["b"]:]
                (d / "fault").write_text(json.dumps(srcs))
                env["TV_FAULT"] = str(d / "fault")
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "plug", "-m", "not timing", u["file"]]
            p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=open(d / "log", "wb"), stderr=subprocess.STDOUT, start_new_session=True)
            running.append((n, u, p, d, time.time()))
        time.sleep(0.05)
        for one in list(running):
            n, u, p, d, t = one
            late = time.time() > end + 45
            if p.poll() is None and not late:
                continue
            if p.poll() is None:
                subprocess.run(["pkill", "-9", "-s", str(p.pid)], check=False)
                p.kill()
                p.wait()
            running.remove(one)
            got = [json.loads(x) for x in (d / "out").read_text().splitlines()] if (d / "out").exists() else []
            rec = {"file": u["file"], "n": n, "rc": p.returncode, "s": round(time.time() - t, 1), "fault": u.get("fault"), "got": got}
            if not got or p.returncode or late:
                rec["log"] = (d / "log").read_text(errors="replace")[-1500:]
            results.append(rec)
            log.append(f"{u['file']} {rec['s']} s rc={p.returncode} {len(got)} records")
            shutil.rmtree(d, ignore_errors=True)
    with gzip.open(out / "res.jsonl.gz", "wt") as h:
        for r in results:
            h.write(json.dumps(r) + "\n")
    undone = sum(1 for r in results if r.get("undone"))
    print("\n".join(log))
    print(f"units {len(units)} undone {undone} seconds {time.time() - T0:.0f}")


main()
