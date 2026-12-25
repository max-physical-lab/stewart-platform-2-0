"""Planted faults in what the author's 41 leave open (batch 6). daown.py OUT PART OF"""
import json, os, re, subprocess, sys
from pathlib import Path
O, part, of = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
OR, ST, MA, IP = "host/served/orders.py", "host/served/realstart.py", "host/rtclient/machine.py", "rtcore/crates/sp2-daemon/src/ipc.rs"
M = [
 ("as it is", OR, "", ""),
 ("the second look asks for a Stop only: not whose lease it is, nor where the machine stands", ST, "live.check_install(s, page, work, since)", "live.check_install(s, page, work, None if again else since)"),
 ("a path's time does not run from the daemon's answer", OR, "        with self._r.lock:\n            mode.t0 = self._r.clock.now()\n", ""),
 ("a stream's target goes to a machine that is not on", OR, ' and r.host.power == "on" and not r.stop_pending()', " and not r.stop_pending()"),
 ("a new connection starts with the last one's word (silent at once)", MA, "self._untimed, self._heard = None, False, 0, None\n        self._rises", "self._untimed = None, False, 0\n        self._rises"),
 ("a hold stands since the hold before it", OR, "        self._held_at = self._renewal = None\n", "        self._renewal = None\n"),
 ("a recovery whose start was not answered keeps its proof", ST, "    if zeros.recovering(mode):\n        zeros.end_turns_proven(s.machine)\n", ""),
 ("the zeros' answer is not awaited before a start", OR, "                    on_their_way.wait()\n", "                    pass\n"),
 ("a new client goes on with the path the last one was sending", IP, "    ch.upload = Upload::None;\n", ""),
]
files = Path("review-scripts/heldrev/da-tests.txt").read_text().split()
emu = [f for f in files if re.search(r"emu_server|tests\.realws|EmuMachine|emulator|rtclient_e2e", Path(f).read_text())]
fast = [f for f in files if f not in emu]
ENV = {**os.environ, "SP2_NO_JOBDESK": "cloud"}
git = lambda *a: subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=x", "-c", "user.email=x@x", *a], check=True)
def run(ts):
    p = subprocess.run(["uv", "run", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "4", *ts], capture_output=True, text=True, env=ENV)
    return p.returncode, sorted(set(re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", p.stdout, re.M))), p.stdout.strip().splitlines()[-1:]
def rust(_):
    p = subprocess.run(["sh", "tools/rust-test.sh", "-p", "sp2-daemon"], capture_output=True, text=True, env=ENV)
    t = p.stdout + p.stderr
    return p.returncode, sorted(l.strip()[:170] for l in t.splitlines() if l.rstrip().endswith("... FAILED") or "error[" in l), [l for l in t.splitlines() if l.startswith("test result")][-3:]
for name, f, a, b in M[part::of]:
    F = Path(f); src = F.read_text(); assert not a or src.count(a) == 1, (name, src.count(a), a)
    steps = [("rust", rust, []), ("emulator", run, emu)] if f.endswith(".rs") else [("fast", run, fast), ("emulator", run, emu)]
    if a:
        F.write_text(src.replace(a, b)); git("commit", "-qam", "planted")
    for what, how, ts in steps:
        rc, red, tail = how(ts)
        with open(O / "daown.jsonl", "a") as g: g.write(json.dumps({"fault": name, "files": what, "n": len(ts), "rc": rc, "red": red, "tail": tail}) + "\n")
        print(name, "|", what, rc, len(red), red[:4], tail, flush=True)
        if rc and a: break
    if a: git("reset", "-q", "--hard", "HEAD~1")
