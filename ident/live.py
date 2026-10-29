"""Recording from the machine through host/machsel.py (`--real --machine real:<device> | emu`): the one step that can be recorded
live today is `can` (a read-only poll, no motion). The others stay the human's recording or the bring-up console's
(host/realsession.py): moving a real machine is not scripted here before the steps that make it safe have passed.

The link needs a CONFIG (host/calib.py). `real:` goes through the host's own gate (host/machsel.py `gate`): the file must
validate AND be signed off (`meta.signed_off`, or measured: a placeholder or identity file is refused), exactly as for the server and
the console; there is no bring-up exception, so before the leg map exists the operator signs a placeholder off (docs/bringup.md §1.2)
or this step is recorded by hand (`RECIPE_CAN`). `emu` is wired as the plant is: the file's calibration when it validates, else identity.
"""

from __future__ import annotations

import json

from .calfile import Refused
from .ctx import Ctx

POLLS, SECONDS, BOOT_WAIT = 6, 0.5, 60.0  # link s


def calibration_so_far(ctx: Ctx, spec=None):
    """(host.calib.Calib, note). `real:`: the host's gate on the file (MachineRefused says why not). Else the file's own
    when it validates, else IDENTITY (the emulator's wiring)."""
    from host import calib, machsel
    if spec is not None and spec.kind == "real":
        try:
            if (c := machsel.gate(spec, ctx.cal.path)) is None:
                raise Refused(f"{spec}: the host's gate returned no calibration")
            return c, "the signed-off calibration in the file"
        except machsel.MachineRefused as e:
            raise Refused(str(e)) from e
    try:
        return calib.validate({k: ctx.cal.get(k) for k in ("version", "legmap", "sign", "turns", "zero")}), "the calibration in the file"
    except calib.CalibrationError:
        return calib.IDENTITY, "identity wiring (no valid calibration yet: steps 1-3 make it)"


def record_can(ctx: Ctx, spec) -> None:
    """Open `spec` (host.machsel.MachineSpec: real or emu), poll it for 0.5 s, write runs/can.json. Refused: `real:` without a
    valid signed-off calibration."""
    from host import machsel
    from host.linkio import Clock, EventLog

    from .step_can import poll_can
    c, note = calibration_so_far(ctx, spec)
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
