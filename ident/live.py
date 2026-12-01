"""The calibration a link would open with (host/session/machsel.py): no step records from the link here. `can` was (`record_can`, its own
open of the G474: a second opener); it is recorded through the hub (`calrun.record {step: "can"}`) or by hand
(`RECIPE_CAN`), and `--real` only analyses.

The link needs a CONFIG (host/link/calmodel.py). `real:` goes through the host's own gate (host/session/machsel.py `gate`): the file must validate and match
the rig's geometry, exactly as for the server and the console; before the leg map exists this step is recorded by hand (`RECIPE_CAN`). `emu` is wired as the plant is: the file's calibration when it validates, else identity.
"""

from __future__ import annotations

from host.base.refused import Refused  # the one refusal (host/base/refused.py)
from .ctx import Ctx


def calibration_so_far(ctx: Ctx, spec=None):
    """(host.link.calmodel.Calib, note). `real:`: the host's gate on the file (MachineRefused says why not). Else the file's own
    when it validates, else IDENTITY (the emulator's wiring)."""
    from host.link import calmodel
    from host.session import machsel
    from core.rig import rig_of  # the gate checks the file's geometry stamp: can opens the real link too, CONFIG included
    if spec is not None and spec.kind == "real":
        try:
            if (c := machsel.gate(spec, ctx.cal.path, rig=rig_of())) is None:
                raise Refused(f"{spec}: the host's gate returned no calibration")
            return c, "the calibration in the file (the host's gate)"
        except machsel.MachineRefused as e:
            raise Refused(str(e)) from e
    try:
        return calmodel.validate({k: ctx.cal.get(k) for k in ("version", "legmap", "sign", "turns", "zero")}), "the calibration in the file"
    except calmodel.CalibrationError:
        return calmodel.IDENTITY, "identity wiring (no valid calibration yet: steps 1-3 make it)"
