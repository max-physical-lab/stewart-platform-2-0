"""Recording from the machine through host/machsel.py (`--real --machine real:<device> | emu`): the one step that can be recorded
live today is `can` (a read-only poll, no motion). The others stay the human's recording or the bring-up console's
(host/realsession.py): moving a real machine is not scripted here before the steps that make it safe have passed.

The link needs a CONFIG (host/calib.py): the calibration so far when the file holds a valid one, else the identity wiring
(calib.IDENTITY) with a notice: the leg map is exactly what steps 1-3 measure, so before it exists the bring-up reads with
the wiring unknown (no motion is commanded).
"""

from __future__ import annotations

import json

from .ctx import Ctx

POLLS, SECONDS, BOOT_WAIT = 6, 0.5, 60.0  # link s


def calibration_so_far(ctx: Ctx):
    """(host.calib.Calib, note): the file's own when it validates, else IDENTITY."""
    from host import calib
    try:
        return calib.validate({k: ctx.cal.get(k) for k in ("version", "legmap", "sign", "turns", "zero")}), "the calibration in the file"
    except calib.CalibrationError:
        return calib.IDENTITY, "identity wiring (no valid calibration yet: steps 1-3 make it)"


def record_can(ctx: Ctx, spec) -> None:
    """Open `spec` (host.machsel.MachineSpec: real or emu), poll it for 0.5 s, write runs/can.json."""
    from host import machsel
    from host.linkio import Clock, EventLog

    from .step_can import poll_can
    c, note = calibration_so_far(ctx)
    print(f"can: opening {spec} with {note}")
    clock = Clock(float(ctx.opts.get("scale") or 1.0))
    machine, emulator = machsel.open_machine(spec, c, clock, EventLog(None, clock))
    try:
        end = clock.now() + BOOT_WAIT  # a cold G474 finds its origins from its calibration first
        while machine.status().state == "booting" and clock.now() < end:
            clock.sleep(0.05)
        poll = poll_can(machine, clock.sleep, SECONDS, POLLS, tec=None, rec=None, addresses=list(c.legmap), firmware=f"{spec} (G474 link)")
    finally:
        machine.close(stop=False)
        if emulator is not None:
            emulator.close()
    ctx.path("can.json").write_text(json.dumps(poll))
