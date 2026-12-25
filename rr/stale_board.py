"""The same three changes on the emulated G474 (the C firmware, tests/realturn_box.py), through the session's own power path (Session.drive_power:
the rules, then the board). `next` names `power reboot LEG` while the hub waits; then the change; then the step as it was named.

  still     nothing changes: the step must be taken (the control)
  lifted    the hub's own looks (realreprobe.power_step) bring every leg back and end the wait; the step is sent while stopped, off and on
  silent    the leg's drive is muted again: the step is sent at once (and, on fresh machines, 0.1 to 1.5 s later: when is it first refused, by whom)
  state     Enable has brought the machine on; the motor supply has been switched off
`taken` is the board's own word (no refusal in its REPLY); `harm`: what the machine is 3 s later. `--break`: the hub's wait rule is
switched off: the silent case must then be taken to the end."""

import math
import sys
import tempfile
from pathlib import Path

import numpy as np

from host.safety import powerrules as r
from host.safety import powerview
from host.served import realreprobe
from tests.realturn_box import SEED, PlantCamera, Rig, boot_machine, look_once
from host.served.realreprobe import Waiting

BREAK = "--break" in sys.argv
if BREAK:
    realreprobe.refuse_while_waiting = lambda *a, **k: None


def ask(rig):
    st = rig.m.status()
    return r.next_steps(powerview.view(rig.s.host, rig.m), r.Ctx("real"), rig.s.waiting, st.back), st


def run(rig, s):
    end = rig.m.plant.t + s
    while rig.m.plant.t < end:
        rig.m.step()


def send(rig, leg):
    try:
        rig.s.drive_power("reboot", leg)
        return "TAKEN"
    except Exception as e:  # noqa: BLE001 the words are the result
        who = "hub" if getattr(e, "code", None) else "board"
        return f"refused by the {who}: {str(e)[:110]}"


def told(rig):
    st = rig.m.status()
    return f"state {st.state} drives {''.join('1' if d == 'on' else '0' for d in st.drives)} unread {[i for i in range(6) if not math.isfinite(st.q[i])]} back {st.back} fault {st.fault!r}"


def waiting_rig(tmp, legs):
    """A hub waiting for `legs`, whose drives lost their power and answer again; the machine off."""
    m = boot_machine(Path(tmp))
    rig = Rig(m, str(Path(tmp) / "last_pose.json"), PlantCamera(m, SEED))
    rig.s.host.lost = None
    for leg in legs:
        m.world.fault(leg, "mute")
        m.world.fault(leg, "lose_enable")
    run(rig, 1.0)
    try:
        m.power("release")
    except ValueError as e:
        print("   release:", e)
    run(rig, 0.8)
    rig.s.waiting = Waiting(list(legs), "their drives gave no read", None, True)
    for leg in legs:
        m.world.fault(leg, "mute", on=False)
    run(rig, 0.8)
    return rig


bad = 0
for legs in ((2,), (0, 2), (0, 1, 2, 3, 4, 5)):
    leg = 2
    for change in ("still", "silent", "lifted", "on", "supply"):
        with tempfile.TemporaryDirectory() as tmp:
            rig = waiting_rig(tmp, legs)
            steps, st = ask(rig)
            print(f"== waits for {legs}, change {change}: next {steps} | {told(rig)}")
            if f"power reboot {leg}" not in steps:
                print("   NOT NAMED: the case says nothing")
                bad += 1
                continue
            if change == "still":
                said = send(rig, leg)
                bad += said != "TAKEN"
                run(rig, 3.0)
                print(f"   {said} | 3 s later {told(rig)}")
            elif change == "silent":
                rig.m.world.fault(leg, "mute")
                said = send(rig, leg)
                print(f"   sent at once: {said}; {told(rig)}")
                run(rig, 3.0)
                print(f"   3 s later {told(rig)}; next {ask(rig)[0]}")
                rig.m.world.fault(leg, "mute", on=False)
                run(rig, 1.0)
                again = ask(rig)[0]
                said = send(rig, leg) if f"power reboot {leg}" in again else "not named"
                run(rig, 3.0)
                print(f"   the drive answers once more: next {again} -> {said}; 3 s later {told(rig)}")
            else:
                if change == "supply":
                    rig.m.motor_power(0)
                    run(rig, 0.3)
                    said = {"supply off": send(rig, leg)}
                else:
                    looks = 0
                    while rig.s.waiting is not None and looks < 80:
                        look_once(rig)
                        looks += 1
                    print(f"   the wait ended after {looks} looks: {rig.s.waiting is None} | {told(rig)}")
                    said = {f"lifted, {rig.m.status().state}": send(rig, leg)}
                    if change == "lifted" and rig.m.status().state != "off":
                        rig.m.power("release")
                        run(rig, 0.5)
                        said[f"lifted, then {rig.m.status().state}"] = send(rig, leg)
                    if change == "on":
                        run(rig, 0.5)
                        if rig.m.status().state != "off":
                            rig.m.power("release")
                            run(rig, 0.5)
                        rig.m.power("enable")
                        run(rig, 1.5)
                        said[f"then {rig.m.status().state}"] = send(rig, leg)
                before = rig.m.truth().copy()
                run(rig, 1.0)
                turned = float(np.degrees(np.abs(rig.m.truth() - before)).max())
                for k, v in said.items():
                    print(f"   {k}: {v}")
                    bad += v == "TAKEN"
                print(f"   1 s later {told(rig)}, cranks turned {turned:.3f} deg")
# the silent leg again: how long the old report stands. One fresh machine a delay, one command each.
print("== the leg silent again, the step sent after a delay (waits for (2,)):")
for delay in (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0, 1.5):
    with tempfile.TemporaryDirectory() as tmp:
        rig = waiting_rig(tmp, (2,))
        rig.m.world.fault(2, "mute")
        run(rig, delay)
        steps, st = ask(rig)
        said = send(rig, 2)
        run(rig, 3.0)
        print(f"   {delay:3.1f} s: next {steps} back {st.back} -> {said} | 3 s later {told(rig)}")
        bad += delay > 0.75 and said == "TAKEN"
print("BAD", bad)
sys.exit(1 if bad else 0)
