import subprocess as sp, time
from hwc.motor.clock import Clock
def run(*a): return sp.run(a, capture_output=True, text=True).stdout
p = run("pgrep", "-f", "python[0-9.]* -m host.emu.emulator").split()[-1]
a = run("ps", "-o", "command=", "-p", p).split()
c = Clock(1.0, a[a.index("--clock") + 1])
def cpu():
    f = open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / 100
time.sleep(15)
c0, w0, m0 = cpu(), c.recs.read(4)[1], time.monotonic()
time.sleep(40)
used, sim, dt = cpu() - c0, c.recs.read(4)[1] - w0, time.monotonic() - m0
print(f"live emulator: {sim / dt:.3f}x real time, {used / dt:.3f} core, {used / sim:.3f} CPU-s per sim s")
