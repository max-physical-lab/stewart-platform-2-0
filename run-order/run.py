"""Each fault of faults.py against the tests, four at a time: which test catches it. `python run-order/run.py quick|slow [ID …]`; OUT: the folder for the logs."""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from faults import FAULTS  # noqa: E402

OUT = Path(os.environ.get("OUT", "/tmp")) / "faults"
QUICK = [f"tests/test_{x}.py" for x in "heard plate_pose_history balance_heard host require_on_settle brake_jump modectx ballplay ball_score ballgate balance_stamp balance_sensing balance_target realsensor drive_label rtrun_tape_ticks command_age rtrun_host_died daemon_dropped estimator sense_ball realball real_sense".split()]
QUICK = [x for x in QUICK if Path(x).exists()]
SLOW = [f"tests/test_{x}.py" for x in "rtclient_e2e plate_pose_emu brake_emu stop_rests balance_ending_emu real_modes_emu".split()]
FAST = [f"tests/test_{x}.py" for x in "heard plate_pose_history balance_heard rtrun_tape_ticks brake_jump modectx balance_stamp realsensor ball_score ballgate drive_label command_age daemon_dropped sense_ball real_sense realball estimator require_on_settle balance_sensing".split()]
FAST = [x for x in FAST if Path(x).exists()]
MEDIUM = [f"tests/test_{x}.py" for x in "host rtrun_host_died ballplay".split()]
EMU = [f"tests/test_{x}.py" for x in "rtclient_e2e plate_pose_emu brake_emu order_emu".split()]
SLOW = [x for x in SLOW if Path(x).exists()]


def run(fault: str, tests: list[str]) -> tuple[int, list[str], str]:
    env = {**os.environ, "FAULT": fault, "PYTHONPATH": str(Path(__file__).parent), "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "mutplug", "-p", "no:cacheprovider", "--tb=line", *(["-x"] if fault else []), "-m", "not timing", *tests], capture_output=True, text=True, env=env)
    return p.returncode, re.findall(r"^(?:FAILED|ERROR) (\S+)", p.stdout, re.M), p.stdout + p.stderr


def one(fault: str, name: str, tests: list[str]) -> bool:
    """Whether the fault got through these tests."""
    OUT.mkdir(parents=True, exist_ok=True)
    rc, failed, text = run(fault, tests)
    (OUT / f"{fault or 'none'}.{name}").write_text(text)
    print(f"{'CAUGHT  ' if rc == 1 and failed else 'passed  ' if rc == 0 else f'rc={rc}    '} {fault or '(none)'} [{name}] {' '.join(failed[:6])}{' …' if len(failed) > 6 else ''}", flush=True)
    return rc == 0


stage, ids = sys.argv[1], sys.argv[2:] or list(FAULTS)
if ids[0].startswith("part="):  # part=K/N: every Nth fault from the Kth on
    k, n = map(int, ids[0][5:].split("/"))
    ids = [x for x in FAULTS if not x.startswith("stood-")][k::n]
tests, at_once = {"quick": (QUICK, 4), "fast": (FAST, 4), "medium": (MEDIUM, 4), "emu": (EMU, 2), "slow": (SLOW, 2)}[stage]
if stage != "emu" and not one("", stage, tests):
    sys.exit("the control (no fault) is red: nothing here counts")
with ThreadPoolExecutor(at_once) as ex:
    list(ex.map(lambda i: one(i, stage, tests), ids))
