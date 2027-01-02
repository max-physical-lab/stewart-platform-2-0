"""The emulated G474 on a pty: the real link's code tested end to end without hardware.

    uv run python -m host.emu.emulator [--plant mujoco|crude] [--ball tennis] [--seed 0] [--booted] [--powered] [--timescale 1] [--camera-fd N]
        EMU_DEVICE=/dev/ttys012      (printed once the machine is built: connect a host to it)
        EMU_CALIB={"turns": [...]}   (the CONFIG's homing turns of where its cranks landed: the host's calibration for it)

The process is hwc/motor/emu/emulator.py's (the pty, the link, the clock) with the Stewart's machine behind it: the C firmware (core + USB codec,
host/emu/board.py) over six SERVO42D models on the CAN buses and the MuJoCo plant (host/emu/plants.py; `--plant crude`: a
unit inertia on each shaft, for the link's own tests): host <-> pty <-> firmware <-> drives <-> plant. It runs on the wall clock
(x `timescale`: hwc/motor/clock.py Clock, the same scale the host uses): the world advances to the clock's time between reads and the
firmware's bytes go out as it writes them. Cold by default as the live session builds one (lying on its stops, booting to `off`
when the host's CONFIG comes); `--booted`: on at pose 0.

Another machine runs the shared process itself (`python -m hwc.motor.emu.emulator --machine <dir> --include <dir> --mjcf <xml>`).

Faults for tests: SIGUSR1 toggles MUTE (the uplink goes silent, the downlink still works), SIGUSR2 DEAF (host frames are ignored: a
G474 whose USB RX hung; its USB_FAULT then fires); and, as lines on stdin (host/emu/process.py: the host's side of this process; its EOF stops the emulator), the drives' (hwc/motor/emu/drivelink.py):
`fault <leg> mute|frozen_f5|trip|lose_enable [off]`, `fault <leg> one_phase <n>` (its next n enables leave it one phase only), `ec <bus> <tec> <rec>` (the bus's error counters, as its ECR would read), and `reboot <cause>` (the firmware powers up again, the drives as they were).
The world (mujoco plant): `ball <act> [json]` (the hand; needs `--camera-fd N`, whose camera looks at the plant and writes its
frames to fd N: host/emu/camwire.py, read by host/emu/emucam.py) and `disturb <json>` (host/emu/worldwire.py). Each line is answered, once
it is done, by one on stdout (EMU_ANSWER), and every 1/30 plant s an EMU_WORLD line reports what only a simulation knows.

What it does not model: the USB bus (no latency, jitter or loss beyond the pty's; hwc/motor/usb.py has those for the simulated link),
bus-off and error frames (the buses are hwc/motor/emu/can.py's); the ESP32-C3 only as host/emu/espwire.py has it (mujoco plant: its plate IMU, gravity and rate); a wiring other than the identity one only by the drive IDs on the legs (`--addr`: the frames of the IDs a swap names reach the other leg's drive; the CONFIG the host gets stays the identity's).

Boundary (docs/entrypoints.md): this is the served stack -- the only prod-identical simulated machine (the SIM hub, the dev hub,
agentbench, the served/safety/link tests), on the link clock behind sp2-daemon. The offline/batch/replay stack is
host/emu/cmachine.py CMachine (plant clock, deterministic, never served); a test that needs seed-determinism, hidden truth or
many trials uses it, one that needs the daemon, the wire or the hub uses this process. The stacks share the firmware, drives and
plant; tests/test_sim_stack_parity.py pins where they must agree."""

from __future__ import annotations

import argparse
import json
import logging
import math

from hwc.serve import qos
from hwc.motor.clock import Clock
from hwc.motor.emu import board as shared, emulator as core
from hwc.motor.emu.record import KEEP
from hwc.ops import jsonlog

from core.rig import rig_of
from host.emu import board as B
from host.emu import geomsim
from host.emu.camwire import CamWire, parse_ball
from host.emu.plants import MujocoPlant
from host.emu.worldwire import WorldWire
from hw.ball import BENCH


class Emulator(core.Emulator):
    """The shared process with what only the Stewart's world has: its camera, ball, disturbances and plate gyro."""

    def __init__(self, board: shared.Board, clock: Clock, cam=None, world=None, room=lambda: core.UP_HELD):
        super().__init__(board, clock, tuple(x for x in (cam, world) if x is not None), room)
        self.cam = cam  # a host/emu/camwire.py CamWire, or None
        self.world = (
            world  # a host/emu/worldwire.py WorldWire (the disturbances, the world report), or None (the crude plant)
        )
        if world is not None:
            world.pace = self.pace

    def _spin(self, deg_s: float) -> None:
        """The whole machine turned about the vertical (0: put down again); only the plate's gyro sees it."""
        if not (esp := [x for x in self.wires if hasattr(x, "spin")]):
            raise ValueError("spin: the crude plant has no plate IMU (--plant mujoco)")
        esp[0].spin[2] = math.radians(deg_s)

    def run_command(self, a: list[str], line: str) -> dict:
        """Also `spin <deg/s>`, `ball <act> [json]` and `disturb <json>`."""
        if a[0] == "spin":
            self._spin(float(a[1]))
        elif a[0] == "ball":
            act, msg = parse_ball(line)
            try:
                if self.cam is None:
                    raise ValueError("the emulator runs without its camera, so it has no ball (--camera-fd)")
                return {"info": self.cam.ball(act, msg)}
            except ValueError as e:  # (a flick with no ball, a throw that is not physical: said, the emulator goes on)
                return {"refused": f"{act}: {e}"}
        elif a[0] == "disturb":
            if self.world is None:
                return {"refused": "the crude plant has no world to disturb (--plant mujoco)"}
            return self.world.command(json.loads(line.split(maxsplit=1)[1]))
        else:
            return super().run_command(a, line)
        return {}

    def skip(self, p, gap: float, step: int) -> None:
        if isinstance(p, MujocoPlant):  # (it counts in its inner plant)
            p.plant.flush()
            p.plant.d.time += gap
            p.plant.s = step
        else:
            super().skip(p, gap, step)


def _parse(argv) -> argparse.Namespace:
    """The emulator's command line."""
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--ball", default=BENCH)
    ap.add_argument("--plant", default="mujoco", choices=("mujoco", "crude"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--booted", action="store_true", help="on at pose 0 instead of cold")
    ap.add_argument(
        "--powered",
        action="store_true",
        help="the motor supply's switch (MPWR) is ON from the boot, the drives fed and answering; the default is the bench's: switch off, every drive dark until the host's `power motor on` (#511). `power motor off|on` act as on the bench either way (#594)",
    )
    ap.add_argument(
        "--addr",
        default=None,
        help="the drive ID on each leg, comma-separated (default 1..n): a wiring other than the identity one, by ID",
    )
    ap.add_argument(
        "--timescale", type=float, default=1.0, help="link seconds per wall second (the host must use the same)"
    )
    ap.add_argument(
        "--clock",
        default=None,
        help="the host's shared clock file (hwc/motor/clock.py Clock path): its link time, its pauses",
    )
    ap.add_argument(
        "--camera-fd",
        type=int,
        default=None,
        help="write the camera's frames to this fd (host/emu/camwire.py; mujoco plant)",
    )
    ap.add_argument("--camera-truth", action="store_true", help="(tests) each row with the ball's true x, y")
    ap.add_argument(
        "--camera-marks",
        action="store_true",
        help="the camera's rows are the board's corners (host/emu/markwire.py), not the ball",
    )
    ap.add_argument(
        "--geometry",
        default="identified",
        choices=("identified", "cad"),
        help="the legs the machine is built on: identified (host/emu/geomsim.py: the calibration store's accepted fit) or cad",
    )
    return ap.parse_args(argv)


def _camera(args: argparse.Namespace, board: shared.Board):
    """The camera's wire (`--camera-fd`), or None."""
    if args.camera_fd is None:
        return None
    plant = board.world.p
    plant = (
        plant.plant if isinstance(plant, MujocoPlant) else plant
    )  # (the MuJoCo adapter's plant; the crude plant is its own)
    if args.camera_marks:
        from host.emu.markwire import MarkWire  # lazy: defers cv2/numba

        return MarkWire(plant, args.camera_fd, args.seed)
    return CamWire(plant, args.camera_fd, args.seed, args.camera_truth)


def esp_wires(plant: str, board: shared.Board, seed: int) -> list:
    """The ESP32-C3 and its plate IMU on USART3 (host/emu/espwire.py): on the mujoco plant (a plate to ride on); none on the crude one."""
    if plant != "mujoco":
        return []
    from host.emu.espwire import EspWire  # lazy: scipy

    return [EspWire(board, seed)]


def main(argv=None) -> None:
    jsonlog.configure()  # the host's one log format (hwc.ops.jsonlog): the emulator's stderr lines are JSON too
    args = _parse(argv)
    qos.follow_parent()  # a live hub's emulator runs ahead of batch work, as the hub does
    twin = args.plant == "mujoco"  # plant/plant.py's machine, with the world around it
    ident = None if args.geometry == "cad" or not twin else geomsim.load_or_refuse(rig_of())
    mech = None if ident is None else ident["legs"]
    lash = None if ident is None else ident["lash"]
    jsonlog.event(
        logging.getLogger(__name__),
        logging.INFO,
        "geometry",
        f"emulator geometry: {'identified' if mech is not None else 'CAD'}{'' if lash is None else ', with the drives backlash'}",
    )
    board = B.build(
        args.seed,
        args.plant,
        args.booted,
        args.ball,
        mech=mech,
        lash=lash,
        keep=KEEP,
        addr=None if args.addr is None else [int(x) for x in args.addr.split(",")],
        powered=args.powered,
    )  # runs for days: bounded records
    clock = Clock(args.timescale, args.clock)
    cam = _camera(args, board)
    world = None
    if twin:  # (a world to disturb and report; the crude plant has none)
        assert isinstance(board.world.p, MujocoPlant)
        inner = board.world.p.plant  # plant/plant.py's Plant
        world = WorldWire(board.world, inner, inner.host_ik, board.err)  # (the host's frame: the machine's own IK)
    tp, device, slave = core.open_pty()
    emu = Emulator(board, clock, cam, world, core.pty_room(slave))
    emu.wires += esp_wires(args.plant, board, args.seed)
    core.run(emu, tp, device, slave)


if __name__ == "__main__":
    main()
