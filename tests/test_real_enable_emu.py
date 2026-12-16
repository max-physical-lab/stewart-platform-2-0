"""Enable on the emulated G474 (crude plant: no stamped assets needed) with a calibrated zero as large as the real machine's (up to 9.5°
per leg): from the first tick the drives are on, the host's angles are the angles they read, and no tick moves a crank. 2026-11-27: the
host dropped that trim at the first 'on' tick and sent the trimmed frame untrimmed: 9.5° on a leg at once (the real machine's rods torn)."""

import numpy as np

from host.session import machsel
from host.served.realsession import Session
from tests.emufix import powered

CAL = np.radians([-9.5, -8.2, 4.1, 8.5, -3.5, 7.6])
SMALL = np.radians([-4.0, -3.0, 2.0, 3.5, -2.0, 3.0])


def test_enable_with_a_large_calibrated_zero_sends_what_the_drives_read():
    s = Session.open(machsel.parse("emu"), scale=0.25, emu=powered({"plant": "crude", "seed": 3}), prepare=False)
    try:
        sent = []
        send = s.machine.send

        def rec(q, t=None):
            st = s.machine.status()
            sent.append((np.array(q), st.q.copy(), st.state))
            return send(q, t)

        s.machine.send = rec
        with s.runner.lock:
            s.host.cal = CAL
        s.clock.sleep(6.0)  # off: the trim ramps to the calibration
        s.drive_power("enable")
        s.clock.sleep(3.0)
        on = [(q, r) for q, r, state in sent if state == "on"]
        assert len(on) > 100 and s.runner.failed is None
        assert max(np.abs(q - r).max() for q, r in on) < np.radians(0.5)  # told what they read
        assert max(np.abs(on[i][0] - on[i - 1][0]).max() for i in range(1, len(on))) < np.radians(
            0.05
        )  # no tick moves a crank
        assert s.host.trim_dropped == 0
    finally:
        s.close()


def test_enable_before_the_trim_ramp_has_finished_moves_no_crank():
    """2026-11-27 on the real machine, 1 s after connect: the calibrated trim was still ramping (2.9°/s) when the drives came on, and the
    ramp then carried on in what the cranks were sent: legs crept 2-6° after Enable. Nothing is driven while off: the trim is the calibration
    at once (a frame, not a move), so what is sent at the first 'on' tick is what is sent at the last."""
    s = Session.open(machsel.parse("emu"), scale=0.25, emu=powered({"plant": "crude", "seed": 3}), prepare=False)
    try:
        sent = []
        send = s.machine.send

        def rec(q, t=None):
            sent.append((np.array(q), s.machine.status().state))
            return send(q, t)

        s.machine.send = rec
        with s.runner.lock:
            s.host.cal = SMALL  # (a larger one is dropped by the judge at Enable: the creep needs a trim that still looks like the setpoint)
        s.clock.sleep(0.4)  # (the ramp, 2.9°/s, needs 1.4 s for the largest leg)
        s.drive_power("enable")
        s.clock.sleep(4.0)
        on = [q for q, state in sent if state == "on"]
        assert len(on) > 100 and s.runner.failed is None
        assert max(np.abs(q - on[0]).max() for q in on) < np.radians(0.3)  # no crank crept
    finally:
        s.close()
