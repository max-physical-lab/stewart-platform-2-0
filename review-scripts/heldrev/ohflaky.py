"""Are the red emulator tests of ohmut.py red for the fault or by themselves? Each with its output, several times. ohflaky.py OUT"""
import os, subprocess, sys
from pathlib import Path
O = Path(sys.argv[1]); L, I = Path("host/session/leasing.py"), Path("host/served/idlepark.py")
HUB = "tests/test_recalibrate.py::test_through_the_hub_a_doubted_machine_ends_at_home_and_trusted"
END = "tests/test_real_modes_emu.py::test_a_trials_end_brings_the_plate_level_before_it_holds_and_no_balance_starts_while_it_does"
TAKES = ("    if not free and gives_lease(live, msg, page):\n        _takes(live, page)\n", "    if not free and gives_lease(live, msg, page):\n")
IDLE = ("Work(live.stops, self._stops))", "Work(live.stops, self._stops, start=False))")
for name, f, swap, tests in (("as it is", L, None, [HUB, END]), ("takes", L, TAKES, [HUB]), ("mode idle", I, IDLE, [HUB])):
    src = f.read_text()
    if swap:
        assert src.count(swap[0]) == 1; f.write_text(src.replace(*swap))
    try:
        for i in range(4):
            p = subprocess.run(["uv", "run", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests], capture_output=True, text=True, env={**os.environ, "SP2_NO_JOBDESK": "cloud"})
            (O / f"{name.replace(' ', '-')}-{i}.txt").write_text(p.stdout[-20000:])
            print(name, i, p.returncode, [l[:200] for l in p.stdout.splitlines() if l.startswith(("FAILED", "ERROR")) or " passed" in l], flush=True)
    finally: f.write_text(src)
