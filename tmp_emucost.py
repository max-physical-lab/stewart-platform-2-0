"""cmp.py old|new idle|stream out.npz [sim_s]: the emulator's state and wire bytes, direct loop."""
import hashlib, os, sys, time
mode, load, out = sys.argv[1:4]
span = float(sys.argv[4]) if len(sys.argv) > 4 else 3.0
sys.path.insert(0, os.getcwd())
import numpy as np
from hwc.motor.clock import Clock
from hwc.motor.emu import emulator as core
from host.emu import board as B, emulator as E
from host.emu.worldwire import WorldWire
c = time.process_time()
lash = np.full(6, 0.004) if os.environ.get("LASH") else None
board = B.build(0, "mujoco", load != "idle", powered=True, keep=65536, lash=lash)
world, app, p = board.world, board.app, board.world.p
inner = p.plant
print("build+landing cpu", round(time.process_time() - c, 2), flush=True)
ww = WorldWire(world, inner, inner.host_ik, board.err)
tp, dev, slave = core.open_pty()
emu = E.Emulator(board, Clock(1.0, None), None, ww, core.pty_room(slave))
emu.wires += E.esp_wires("mujoco", board, 0)
ghost = board.ghost
if load == "move":
    from hwc.motor import wire
    from hwc.motor.fwcfg import machine
    from host.emu.corebuild import BUILD
    mdef, hold, sent = machine(BUILD.header), np.array(ghost.q), [0]
t0 = world.p.t
emu.base = t0
q, h, wire_n = [np.r_[inner.d.qpos, inner.d.qvel]], hashlib.sha256(), 0
c = time.process_time()
while world.p.t < t0 + span:
    if load == "move" and world.p.t > t0 + 0.5:
        board.ghost = None
        while t0 + 0.5 + sent[0] / 800 <= world.p.t:
            k = sent[0]
            app.rx(world.p.t, wire.encode(wire.Target(-500.0 + k / 800, hold + 0.03 * np.sin(6.28 * k / 800)), mdef))
            world.emit()
            sent[0] += 1
    elif ghost:
        ghost.feed(world.p.t)
    world.advance(min([world.p.t + 0.004, *(x.next_event() for x in emu.wires)]))
    world.emit()
    for x in emu.wires:
        x.pump()
    b = app.up_bytes()
    if b:
        h.update(bytes(b)); wire_n += len(b)
    q.append(np.r_[world.p.t, inner.d.qpos, inner.d.qvel][1:])
cpu = time.process_time() - c
print(f"per sim s: {cpu / span:.3f} CPU-s")
if out != "-": np.savez(out, q=np.array(q), h=h.hexdigest(), n=wire_n, t=world.p.t)
print(mode, load, "state", app.state, "cpu", round(cpu, 2), "qpos range", float(np.ptp(np.array(q)[:, :len(inner.d.qpos)], axis=0).max()), "bytes", wire_n, h.hexdigest()[:16])
