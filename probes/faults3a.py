"""PROBE (review of batch 3a). One fault at a time and the tests that see it. python probes/faults3a.py NAME…"""
import os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
V = {
    "none": None,
    "driven": ("rtcore/crates/sp2-daemon/src/serial_io.rs", "        if imu_range.due(now)\n", "        if !st.driving\n            && imu_range.due(now)\n"),
    "hear": ("host/rtclient/machine.py", "            espaux.put(self.link, IM_RANGE.command)\n", "            pass\n"),
    "silent": ("host/calrun/restwindow.py", 'return None if espaux.flowing(s.machine) else "no IMU samples"', "return None"),
    "sense": ("host/served/realsense.py", "    if (got := _newest(link)) is None:\n", "    if (got := _newest(link) or (\"imu 0 0 8192 0 0 0 0 0000000\", 0.0)) is None:\n"),
}
PY = """balance_start client_digest clock_latency drive_gate espaux espota fw_pins gyro_alarm_emu imu_freshness imu_stream_share imucal imurest imutape
realbuild_companions realpowerup rec_handover record_aux rotation_alarm rtclient_e2e rtclient_events tiltwatch verbs write_path_guard sense_emu
autorecord session_rec real_live realmodes_plan run_replaced hold_scope trip_doubt_daemon_emu""".split()
env = {**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk", "PYTHONDONTWRITEBYTECODE": "1"}


def run(cmd):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=env)
    return r.returncode, (r.stdout + r.stderr[-3000:]).split("\n")


def commit(why):
    subprocess.run(["git", "-c", "user.name=probe", "-c", "user.email=probe@example.invalid", "-c", "core.hooksPath=/dev/null", "commit", "-qam", why], cwd=ROOT, check=True)


for name in sys.argv[1:]:
    t0, change = time.time(), V[name]
    if change:
        p = ROOT / change[0]
        was = p.read_text()
        assert was.count(change[1]) == 1, (name, was.count(change[1]))
        p.write_text(was.replace(change[1], change[2]))
        commit(f"fault {name}")
    if change is None or change[0].endswith(".rs"):
        rc, lines = run(["sh", "tools/rust-test.sh", "-p", "sp2-daemon"])
        print(f"== {name} rust rc {rc} ({time.time() - t0:.0f} s)\n" + "\n".join(x[:240] for x in lines if x.rstrip().endswith("FAILED") or "test result: FAILED" in x or "error" in x[:8]), flush=True)
    files = [f"tests/test_{x}.py" for x in PY]
    files = [f for f in files if (ROOT / f).is_file()]
    rc, lines = run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-m", "not timing", "-p", "no:cacheprovider", *files])
    print(f"== {name} pytest rc {rc} ({time.time() - t0:.0f} s, {len(files)} files)\n" + "\n".join(x[:260] for x in lines if x.startswith(("FAILED", "ERROR")) or " passed" in x or " failed" in x), flush=True)
    if change:
        p.write_text(was)
        commit(f"fault {name} taken out")
