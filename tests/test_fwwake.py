"""A kernel run that delivered frames off the buses (balance/fwread.py deliver: the firmware rewoken,
its wake W_EXACT, the kernel's own sends left out of it) and then stopped at `ready` (a slot frame or
a stale fit at the timer's tick it leaves to the Python) must not leave the firmware asleep past that
send: idled takes the wake with every send (host/firmware.py `_send_wake`), so the Python's _events
runs on that very step. Checked after every kernel run of tests/test_live_parity.py's story, the case
itself seen."""

from typing import Any

from balance import f5slots as S
from host.live import Live
from tests.test_live_parity import STEPS


def test_a_stopped_kernel_run_leaves_the_firmware_awake_for_its_sends(rig_json):
    s: Any = Live(rig_json, lambda m: None, seed=11)  # (its runner is made later)
    run, fw, p = s.runner, s.runner.machine.fw, s.plant
    idle, idled, seen = run._idle, run.machine.idled, {"rewoken": False, "case": 0, "due": 0}

    def rewoken(wake):
        seen["rewoken"] = True
        idled(wake)

    def checked(end, force=0):
        seen["rewoken"] = False
        ran = idle(end, force)
        if not fw.banked or not fw.KF[S.ON]:  # (the kernel's slots)
            return ran
        t = p.t
        mine = [j for k, b in enumerate(fw.bus) if fw.BI[k, S.ELIG] for j in b.legs]
        due = any(fw.send_at[j] <= t for j in mine) or (fw.KF[S.ALL] and fw.tim_next <= t)
        if due:
            seen["due"] += 1
            seen["case"] += seen["rewoken"]
            assert fw.wake <= t, (t, fw.wake)
        return ran

    run._idle, run.machine.idled = checked, rewoken
    for cmd, seconds in STEPS:
        if cmd:
            s._apply(cmd)
        run.advance(p.t + seconds)
        s._power()
    assert seen["case"] > 0, seen  # a run rewoken (frames delivered) that stopped with a send of the kernel's due
