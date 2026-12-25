"""The table of evidence stewart-3071d8a7c.md#reboot, and the same with no wait, over every state, a drive on, and every Status.back."""
from collections import Counter
from host.base.refused import Refused
from host.safety import powerrules as r
from host.served.realreprobe import Waiting, refuse_while_waiting
from host.served.realturn import next_commands

real = r.Ctx("real")


def hub(w, v, a, leg, back):
    try:
        refuse_while_waiting(r.effective_waiting(v, w), a, leg=leg, back=back, reads_all=v.reads_all)
        r.check(a, v, r.Ctx("real", leg=leg, back=back))
    except Refused as e:
        return e.code
    return None


n, bad, shown = Counter(), Counter(), 0
for motor in ("on", "off", None):
    for state in ("off", "fault", "stopped", "on", "booting", "enabling"):
        for missing in range(64):
            legs = tuple(i for i in range(6) if missing >> i & 1)
            first_on = tuple("on" if legs and i == legs[0] else "off" for i in range(6))
            for drives in dict.fromkeys((("off",) * 6, first_on)):
                v = r.View(state=state, drives=drives, qok=63 ^ missing, unread=legs, motor=motor)
                for bits in [*range(64), None]:
                    back = None if bits is None else tuple(i for i in range(6) if bits >> i & 1)
                    for w in (None, Waiting(list(legs), "no encoder read", None, True)):
                        key = "wait" if w else "no wait"
                        n[key] += 1
                        can = r.can_all(v, real, w, back)
                        steps = next_commands(r.next_steps(v, real, w, back), None if w is None else {"next": []}, back)
                        named = [int(s.split()[2]) for s in steps if s.startswith("power reboot ")]
                        taken = [i for i in r.reboot_legs(v) if hub(w, v, "reboot", i, back) is None]
                        if not can["stop"]["ok"] or not r.verdict("stop", v, real).ok:
                            bad[key, "stop"] += 1
                        if can["reboot"]["legs"] != taken:
                            bad[key, "can != taken"] += 1
                        if named != taken:
                            bad[key, "next != taken", "motor", motor] += 1
                            if shown < 8:
                                shown += 1
                                print("CASE", key, motor, state, drives, legs, back, "named", named, "taken", taken, steps)
                        if can["reboot"]["ok"] != bool(taken):
                            bad[key, "ok != taken"] += 1
                        if back is not None and any(i not in back for i in taken):
                            bad[key, "a silent leg taken"] += 1
                        for s in steps:
                            p = s.removesuffix(" (once off)").removesuffix(" (once at rest)").split()
                            if p[0] == "power" and p[1] not in ("motor",) and "once" not in s and hub(w, v, p[1], int(p[2]) if p[1] == "reboot" else None, back):
                                bad[key, "a named step refused: " + s] += 1
print(dict(n), "mismatches", dict(bad))
