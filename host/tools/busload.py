"""The CAN bus load of the current G474 firmware on the machine model: `uv run python -m host.tools.busload`.

Same machine, sweep and clock draws as host/session/delivery.py's ripple (1 Hz yaw sweep after the rest, quiet USB,
the G474's timer at each phase), so the number is the one the delivery budget was measured on. Load per bus =
wire time its frames take (hw/can.py Bus.bits, frame_time per frame) / the window's length; the firmware is
the one compiled from firmware/g474/core (FW_FLAG_EVERY from fw_cfg.h). Prints one line per run and the summary."""

import numpy as np

from host.session.delivery import STEADY, quiet_usb
from host.emu.cmachine import CMachine
from host.session.host import Follow, Host
from host.machine.machine import machine_clocks
from host.session.runner import Runner
from host.machine.machine import FW_TICK
from host.machine.timing import PHASES, RATE_INT, REST_HOLD_S, SECONDS, SEEDS
from plant.plant import Plant

PHASE_STEP = 4  # every 4th of the PHASES timer phases: the load is the same at each (a per-frame sum)


def load(seed: int, phase: float) -> list[float]:
    """Each bus's load (fraction of wire time) over the sweep's window."""
    clocks, tim = machine_clocks(np.random.default_rng(seed))
    tim = (tim[0], phase * FW_TICK)
    p = Plant(None, clocks=clocks)
    m = CMachine(plant=p, seed=seed, tim=tim, usb=True, jitter=STEADY).boot()
    host = Host(p.rig, RATE_INT)
    m.calibrate_host(host)
    run = Runner(host, m)
    run.advance(p.t + REST_HOLD_S)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])
    before, t0 = [b.bits for b in m.world.buses], p.t
    run.advance(t0 + SECONDS)
    elapsed = p.t - t0
    return [(b.bits - b0) / elapsed for b, b0 in zip(m.world.buses, before, strict=True)]


def main() -> None:
    runs = []
    with quiet_usb():
        for seed in SEEDS:
            for k in range(0, PHASES, PHASE_STEP):
                loads = load(seed, k / PHASES)
                runs.append(max(loads))
                print(f"seed {seed} phase {k}/{PHASES}: bus loads {[round(x, 4) for x in loads]}", flush=True)
    print(
        f"max bus load {max(runs):.4f}  mean {np.mean(runs):.4f}  over {len(runs)} runs "
        f"(seeds {list(SEEDS)}, phases {list(range(0, PHASES, PHASE_STEP))}/{PHASES})"
    )


if __name__ == "__main__":
    main()
