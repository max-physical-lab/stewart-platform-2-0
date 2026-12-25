"""PROBE (review of batch 3a). The gyro alarm's state through the machine's states on the emulated machine, with no recording running:
how long after each event it watches again. Then what an idle hub costs. python probes/states3a.py"""
import os, resource, subprocess, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp())
os.environ["SP2_STATE_DIR"], os.environ["SP2_CALIBRATION"] = str(tmp / "state"), str(tmp / "cal.json")
from host.link.wire import AuxLine
from host.machine import espaux
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered
from tests.rtstub import sp2_daemon_binary

print("daemon", sp2_daemon_binary(), flush=True)


def look(s):
    st = s.machine.stats
    return st.get("gyro_state"), s.machine.status().state, espaux.stream_ranges(s.machine) is not None


def trace(s, name, secs):
    """The changes of (alarm, board, ranges known to the hub) over `secs`, each with its time."""
    t0, last, out, on, seen = s.clock.now(), None, [], 0, 0
    while (t := s.clock.now() - t0) < secs:
        now = look(s)
        if now != last:
            out.append(f"{t:.2f}:{now[0]}/{now[1]}{'' if now[2] else '/ranges?'}")
            last = now
        if now[1] == "on":
            on += 1
            seen += now[0] == "watching"
        s.clock.sleep(0.01)
    print(f"{name:34s} on and watching {seen}/{on}  " + "  ".join(out[:14]), flush=True)


def do(name, fn):
    try:
        fn()
    except Exception as e:
        print(f"{name}: {type(e).__name__}: {str(e)[:200]}", flush=True)


def cpu(pid):
    f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")


def kids():
    out = subprocess.run(["ps", "-eo", "pid,ppid,args"], capture_output=True, text=True).stdout.splitlines()[1:]
    return {int(x.split()[0]): x.split(None, 2)[2][:60] for x in out if x.split()[1] == str(os.getpid()) and "ps -eo" not in x}


s = Session.open(machsel.parse("emu"), scale=1.0, emu=powered({"booted": True, "seed": 3}), prepare=False)
try:
    trace(s, "opened, off", 3.0)
    do("enable", lambda: s.drive_power("enable"))
    trace(s, "enable", 4.0)
    s.machine.esp("imu 0", 0.0)
    trace(s, "on, the stream stops", 6.0)
    try:
        for q in ("ping",):
            s.machine.esp(q, 0.1)
    except ValueError as e:
        print("ping", e)
    s.machine.esp("imu cfg 1 0 3", 0.0)
    trace(s, "on, someone sets 250 dps", 6.0)
    do("stop", lambda: s.drive_power("stop"))
    trace(s, "stop", 3.0)
    do("enable", lambda: s.drive_power("enable"))
    trace(s, "enable after the stop", 3.0)
    s.emulator.command("fault 2 trip")
    trace(s, "a drive trips", 4.0)
    s.emulator.command("fault 2 trip off")
    do("clear", lambda: s.drive_power("clear"))
    trace(s, "clear", 2.0)
    do("release", lambda: s.drive_power("release"))
    trace(s, "release", 2.0)
    do("enable", lambda: s.drive_power("enable"))
    trace(s, "enable after the fault", 4.0)
    s.emulator.command("reboot 2")
    trace(s, "the G474 restarts while on", 12.0)
    do("enable", lambda: s.drive_power("enable"))
    trace(s, "enable after the restart", 4.0)
finally:
    s.close()

s = Session.open(machsel.parse("emu"), scale=1.0, emu=powered({"booted": True, "seed": 3}), prepare=False)
try:
    s.clock.sleep(10.0)
    k = kids()
    n0, c0, t0, m0 = len(s.machine.link.aux_rx), {p: cpu(p) for p in [os.getpid(), *k]}, time.time(), s.machine.link._seq
    time.sleep(60.0)
    dt = time.time() - t0
    lines = ((s.machine.link._seq or 0) - (m0 or 0)) % 65536
    aux = [m.text for _, m in list(s.machine.link.aux_rx)[-2000:] if m.text.startswith("imu ")]
    print(f"idle {dt:.0f} s: lines/s {lines / dt:.1f}, imu line mean {sum(map(len, aux)) / max(1, len(aux)):.1f} characters, longest {max(map(len, aux), default=0)}")
    for p, c in c0.items():
        print(f"  cpu {100 * (cpu(p) - c) / dt:5.1f} %  {'hub (this process)' if p == os.getpid() else k[p]}")
finally:
    s.close()

print("== the hub's word on the ranges after an ESP restart")
clock = SimpleNamespace(now=lambda: 0.0)
meter = SimpleNamespace(reset=lambda *a: None, local=lambda *a: float("nan"), heard=lambda *a, **k: None, ping=lambda *a: None)
h = espaux.Heard(meter)
seq = 0
for t, x in [(1.0, "ok imu accel=4g gyro=500dps dlpf=3"), (2.0, "pong 90000000"), (3.0, "boot"), (3.05, "ok imu accel=4g gyro=500dps dlpf=3"),
             (3.1, "imu 1 2 3 4 5 6 7 0000100"), (9.0, "pong 6000000"), (9.1, "imu 1 2 3 4 5 6 7 0600100")]:
    h(t, AuxLine(seq, x), 0)
    seq += 1
    print(f"  {t:5.2f} {x:40s} ranges known: {h.cfg is not None}")
