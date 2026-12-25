"""Reader 2's faults in the host, client and page part of the check stroke (throwaway). `python tests/r2/mut_host.py K N`: the cases K of N."""

import subprocess
import sys
from pathlib import Path

ENABLE = "tests/test_enable_proof_emu.py"
CASES = [
    ("the booted emulator never strokes again", "host/emu/board.py", "    app.prove(True)\n", "    pass\n", [ENABLE, "tests/test_recalibrate.py"]),
    ("the in-process machine never strokes again", "host/emu/cmachine.py", "            self.app.prove(True)\n", "            pass\n", ["tests/test_cmachine.py", "tests/test_motor_supply_emu.py", "tests/test_sim_stack_parity.py", "tests/test_ident_bringup.py"]),
    ("the plate IMU is let go in a long Enable", "host/served/driveimu.py", 'host.power in ("on", "enabling")', 'host.power in ("on",)', ["tests/test_gyro_alarm_emu.py", "tests/test_imu_stream_share.py", "tests/test_enable_proof_emu.py"]),
    ("one_phase is never used up", "host/emu/drivelink.py", "                self.one_phase -= 1", "                self.one_phase -= 0", [ENABLE]),
    ("the client waits for one stroke only", "host/client/api.py", '(1 + const("PROVE_TRIES"))', "1", ["tests/test_client_power_wait.py", "tests/test_client_hub.py"]),
    ("the host's constant ends with its own window", "host/session/host.py", 'self.energizing = self.power == "enabling" or ', "self.energizing = ", ["tests/test_host_switch.py", "tests/test_require_on_settle.py"]),
    ("the slow clock comes in the stroke", "host/served/emurate.py", 'RESTING = (', 'RESTING = ("enabling",', ["tests/test_emurate.py"]),
    ("the page is busy until on", "web/control/proto/confirm.js", "[ENABLING, ON].includes(stateOf(f))", "[ON].includes(stateOf(f))", ["tests/control_busy_commands.test.mjs", "tests/control_inflight.test.mjs"]),
    ("the page says it checks while it clears", "web/control/power.js", "p0?.state === ENABLING", "PASSING.includes(p0?.state)", ["tests/control_busy_commands.test.mjs", "tests/control_power.test.mjs", "tests/control_cards.test.mjs"]),
    ("the Enable title of the page says nothing of the motion", "web/control/power.js", " From off, the plate first moves about 3 mm and back", "", ["tests/control_busy_commands.test.mjs"]),
    ("the second stroke's threshold of the scan is 10 s", "host/analysis/followscan.py", 'const("PROVE_T") + 0.2', 'const("PROVE_T") + 10.0', ["tests/test_followscan.py"]),
]


def run(tests):
    return [(t, subprocess.run(["sh", "tools/test-one.sh", t], capture_output=True, text=True)) for t in tests if Path(t).exists()]


def main(k, n):
    bad = 0
    for name, path, old, _, _ in CASES:
        assert Path(path).read_text().count(old) == 1, (name, Path(path).read_text().count(old))
    if n > 99:
        return
    for i, (name, path, old, new, tests) in enumerate(CASES):
        if i % n != k:
            continue
        p = Path(path)
        s = p.read_text()
        assert s.count(old) == 1, (name, s.count(old))
        t = s.replace(old, new)
        assert t != s, name
        try:
            p.write_text(t)
            got = run(tests)
        finally:
            p.write_text(s)
        red = [(t, r) for t, r in got if r.returncode]
        print(("caught " if red else "LIVE   ") + name + ": " + ", ".join(f"{t.split('/')[-1]} rc={r.returncode}" for t, r in got), flush=True)
        for t, r in red[:1]:
            for x in [x for x in r.stdout.splitlines() if x.startswith(("FAILED", "✖", "not ok", "ERROR")) or "✖" in x][:3]:
                print("        " + x[:200], flush=True)
        bad += not red
    print(f"{bad} live")


main(int(sys.argv[1]), int(sys.argv[2]))
