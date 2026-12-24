"""Board-level refusal on the emulated G474 (C firmware): a leg it names ambiguous, `power reboot` sent twice as `next` names it, nothing else changed.
Prints the frame's `next` before and after each try, and how the board answered. Cases: no fresh camera pose; a fresh pose but no reference angle on file."""
import math, os, sys, tempfile
from pathlib import Path
import numpy as np
from host.safety import powerrules as r, powerview
from host.served import realturn
from tests.realturn_box import LEG, MOVE, SEED, PlantCamera, Rig, boot_machine, look_once, power_back, power_gap

def frame_next(rig):
    s, st = rig.s, rig.m.status()
    s.host.lost = None
    v = powerview.view(s.host, s.machine)
    steps = r.next_steps(v, r.Ctx("real"), s.waiting, st.back)
    w = realturn.waiting_view(s)
    return realturn.next_commands(steps, w, st.back), st, w

def case(name, camera_on, drop_ref):
    with tempfile.TemporaryDirectory() as tmp:
        m = boot_machine(Path(tmp))
        rig = Rig(m, str(Path(tmp) / "last_pose.json"), PlantCamera(m, SEED, on=camera_on))
        power_gap(m, {LEG: MOVE})
        if drop_ref:
            Path(rig.keeper.path).unlink()
        power_back(rig)
        for _ in range(40):
            if look_once(rig): break
        print(f"== {name}: waiting", rig.s.waiting is not None, "configs", rig.configs, "host's own reboots of the leg", rig.reboots.count(LEG))
        if rig.s.waiting is None: return
        for k in range(3):
            nxt, st, w = frame_next(rig)
            print(f"look {k}: next {nxt} | state {st.state} legs with no angle {[i for i in range(6) if not math.isfinite(st.q[i])]} back {st.back} | leg {LEG}: {w['turns'].get(str(LEG))}")
            want = f"power reboot {LEG}"
            if want not in nxt:
                print("   not named; stop here"); break
            n0 = rig.reboots.count(LEG)
            try:
                rig.m.power("reboot", LEG); said = "taken by the board"
            except Exception as e:
                said = f"{type(e).__name__}: {e}"
            for _ in range(25): look_once(rig)
            st = rig.m.status()
            print(f"   sent {want}: {said}; after 25 looks the leg reads {float(st.q[LEG])}, fault {st.fault!r}, reboots of the leg since: {rig.reboots.count(LEG) - n0} (1 = only this one)")
case("no fresh camera pose", False, False)
case("fresh camera pose, no reference angle on file", True, True)
case("control: fresh camera pose and reference", True, False)
