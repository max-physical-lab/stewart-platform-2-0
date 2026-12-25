"""Why is one test red when all emulator files run in one go and green in the gate? The same run with its output; then the tests its worker ran before it, alone on the machine,
in the same order (order or load?); then halved until few are left. ohorder.py OUT"""
import os, re, subprocess, sys, time
from pathlib import Path
O = Path(sys.argv[1])
END = "tests/test_real_modes_emu.py::test_a_trials_end_brings_the_plate_level_before_it_holds_and_no_balance_starts_while_it_does"
files = Path("review-scripts/heldrev/oh-tests.txt").read_text().split()
emu = [f for f in files if re.search(r"emu_server|tests\.realws|EmuMachine|emulator", Path(f).read_text())]
def run(name, args):
    t = time.time()
    p = subprocess.run(["uv", "run", "python", "-m", "pytest", "-v", "-p", "no:cacheprovider", *args], capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud"})
    (O / f"{name}.txt").write_text(p.stdout[-400000:])
    red = re.findall(r"^FAILED (\S+)", p.stdout, re.M)
    why = [l[:300] for l in p.stdout.splitlines() if l.startswith("E  ")][:8]
    print(name, "rc", p.returncode, f"{time.time() - t:.0f} s", "RED" if END in red else "green", [r for r in red if r != END][:4], why, flush=True)
    return END in red, p.stdout
run("alone-0", [END]); run("alone-1", [END])
run("its-file", ["tests/test_real_modes_emu.py"])
for k in range(2):
    red, said = run(f"all-{k}", ["-n", "4", *emu])
    if red: break
if red:
    got = re.findall(r"^\[(gw\d)\] \[ *\d+%\] (?:PASSED|FAILED|SKIPPED|XFAIL|ERROR) (\S+(?: .*)?)$", said, re.M)
    w = next(g for g, t in got if t.startswith(END))
    before = [t for g, t in got if g == w]
    before = before[: next(i for i, t in enumerate(before) if t.startswith(END))]
    print("on", w, len(before), "tests before it, the last:", before[-5:], flush=True)
    red, _ = run("same-order-no-load", [*before, END])
    n = 0
    while red and len(before) > 1 and n < 9:
        n += 1; h = len(before) // 2
        red, _ = run(f"half-{n}-late", [*before[h:], END])
        if red: before = before[h:]; continue
        red, _ = run(f"half-{n}-early", [*before[:h], END])
        before = before[:h] if red else before
    print("left:", before[:12], flush=True)
