"""Six planted faults at the joins of batch 5 (one state for hold, park and cancel): which tests go red. The files without the emulator first; those with it only when all
of them stay green. ohmut.py OUT PART OF"""
import json, os, re, subprocess, sys
from pathlib import Path
O, part, of = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
L, W, K, I, P = "host/session/leasing.py", "host/session/leasing.py", "host/session/powerverb.py", "host/served/idlepark.py", "host/served/realpark.py"
M = [
 ("as it is", L, [("", "")]),
 ("a plain command that takes the lease is nobody new", L, [("    if not free and gives_lease(live, msg, page):\n        _takes(live, page)\n", "    if not free and gives_lease(live, msg, page):\n")]),
 ("a bench hold's end ends the work after the hold, not before", W, [
   ("        _end_under(live, before, why)\n", ""),
   ("            live.hold()\n            return\n        live.idle.pin(RAN_OUT)\n", "            live.hold()\n            _end_under(live, before, why)\n            return\n        live.idle.pin(RAN_OUT)\n"),
   ('stand until someone releases them"\n        )\n', 'stand until someone releases them"\n        )\n        _end_under(live, before, why)\n')]),
 ("an Enable asks for a Stop only", K, [("        work.check()  # the final", "        live.stops.check(work.epoch)  # the final")]),
 ("a `mode idle` leaves the idle park's start", I, [("Work(live.stops, self._stops))", "Work(live.stops, self._stops, start=False))")]),
 ("a certification that is over is still use of the machine", I, [("(live.planning is not None and live.planning.work.over is None)", "live.planning is not None")]),
 ("a mode put in on released drives runs on", P, [("            live.hold()\n            session.log", "            live.hold(ends=go)\n            session.log")]),
]
files = Path("review-scripts/heldrev/oh-tests.txt").read_text().split()
emu = [f for f in files if re.search(r"emu_server|tests\.realws|EmuMachine|emulator", Path(f).read_text())]
fast = [f for f in files if f not in emu]
def run(ts):
    p = subprocess.run(["uv", "run", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "4", *ts], capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud"})
    return p.returncode, sorted(set(re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", p.stdout, re.M))), p.stdout.strip().splitlines()[-1:]
for name, f, swaps in M[part::of]:
    F = Path(f); src = F.read_text(); new = src
    for a, b in swaps:
        assert not a or new.count(a) == 1, (name, new.count(a), a); new = new.replace(a, b) if a else new
    try:
        F.write_text(new)
        for what, ts in (("fast", fast), ("emulator", emu)):
            rc, red, tail = run(ts)
            with open(O / "ohmut.jsonl", "a") as g: g.write(json.dumps({"fault": name, "files": what, "n": len(ts), "rc": rc, "red": red, "tail": tail}) + "\n")
            print(name, "|", what, rc, len(red), red[:4], tail, flush=True)
            if rc and name != "as it is": break
    finally: F.write_text(src)
