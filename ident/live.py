"""The calibration a link would open with (host/machsel.py): no step records from the link here. `can` was (`record_can`, its own
open of the G474: a second opener, 13 §A3); it is recorded through the hub (`calrun.record {step: "can"}`, P3.5c) or by hand
(`RECIPE_CAN`), and `--real` only analyses.

The link needs a CONFIG (host/calib.py). `real:` goes through the host's own gate (host/machsel.py `gate`): the file must
validate AND carry a sign-off that holds for its wiring (host/calsign.py; a placeholder or identity file is refused until the operator signs
it off with `host.calcli signoff`), exactly as for the server and the console; there is no bring-up exception, so before the leg map exists the operator signs a placeholder off (docs/bringup.md §1.2)
or this step is recorded by hand (`RECIPE_CAN`). `emu` is wired as the plant is: the file's calibration when it validates, else identity.
"""

from __future__ import annotations

from host.refused import Refused  # the one refusal (host/refused.py)
from .ctx import Ctx


def calibration_so_far(ctx: Ctx, spec=None):
    """(host.calib.Calib, note). `real:`: the host's gate on the file (MachineRefused says why not). Else the file's own
    when it validates, else IDENTITY (the emulator's wiring)."""
    from host import calib, machsel
    from host.realtwin import rig_of  # noqa: PLC0415 (the gate checks the file's geometry stamp: can opens the real link too, CONFIG included)
    if spec is not None and spec.kind == "real":
        try:
            if (c := machsel.gate(spec, ctx.cal.path, rig=rig_of())) is None:
                raise Refused(f"{spec}: the host's gate returned no calibration")
            return c, "the signed-off calibration in the file"
        except machsel.MachineRefused as e:
            raise Refused(str(e)) from e
    try:
        return calib.validate({k: ctx.cal.get(k) for k in ("version", "legmap", "sign", "turns", "zero")}), "the calibration in the file"
    except calib.CalibrationError:
        return calib.IDENTITY, "identity wiring (no valid calibration yet: steps 1-3 make it)"
