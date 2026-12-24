"""A step taken after what made it right has gone, at the hub's own execution path (Session.power_rules, the real method on a stub session).

For each of the matrix's 1,456 inputs (matrix.py), each step `next` gives there, and each change between the suggestion and the execution:
  lifted    every leg reads again and the wait is gone (the state off, fault, stopped or on)
  silent    the wait stands, the step's leg no longer answers (alone, or no leg does)
  state     the wait stands, and the machine's state, the leg's drive, the leg's own read, the supply or the link is another
the step is executed. It is `stale` when the hub, asked again, no longer offers it (powerrules.can_all on the new instant). A stale step
must be refused: by the hub, or, where the hub lets it on, by the board (fw_power.c fw_reboot's rule, repeated here as `board_no`; stale_board.py runs the
real firmware). `accepted` counts stale steps nobody refuses: the bar is 0.
`--break`: the hub judges with the heartbeat report of the suggestion's instant (a cached `back`): must count accepted > 0."""

import sys
from collections import Counter
from types import SimpleNamespace

import numpy as np

from host.base.linkvocab import POWER_STATES, Status
from host.base.refused import Refused
from host.safety import powerrules as r
from host.served.realreprobe import Waiting
from tests.livestub import session_stub

CACHED = "--break" in sys.argv
real = r.Ctx("real")


class Machine:
    hold_enable, clearable = None, False

    def set(self, state, unread, back, drives=("off",) * 6, motor="on", lost=None):
        q = np.array([np.nan if i in unread else 0.1 for i in range(6)])
        self.st = Status(np.where(np.isnan(q), np.nan, 1.0), q, state, drives, None, False, 1.0, 0.0, back)
        self.qok, self.motor, self.lost = 63 & ~sum(1 << i for i in unread), motor, lost

    def status(self):
        return self.st

    def motor_supply(self):
        return self.motor


m = Machine()
s = session_stub(machine=m, host=SimpleNamespace(lost=None, enc=None))
s.runner.enable_late = None


def wait(legs):
    return Waiting(list(legs), "no encoder read", None, True) if legs else None


def view():
    from host.safety import powerview

    return powerview.view(s.host, m)


def board_no(leg):
    """fw_power.c fw_reboot on this instant: why it refuses, None: it takes it."""
    if m.motor == "off":
        return "supply"
    if m.st.state not in ("off", "fault"):
        return "state"
    if m.qok >> leg & 1:
        return "angle known"
    return "not disabled" if m.st.drives[leg] != "off" else None


def execute(leg, was_back):
    if CACHED:
        m.st = Status(*[was_back if f == "back" else getattr(m.st, f) for f in m.st.__dataclass_fields__])
    try:
        s.power_rules("reboot", leg)
    except Refused as e:
        return f"hub:{e.code}"
    if (no := board_no(leg)) is not None or m.lost is not None:
        return f"board:{no or 'link'}"
    return "accepted"


n, codes = Counter(), {}
for state in ("off", "fault"):
    for missing in range(1, 64):
        legs = tuple(i for i in range(6) if missing >> i & 1)
        for bits in range(64):
            if bits & ~missing:
                continue
            back = tuple(i for i in legs if bits >> i & 1)
            m.set(state, legs, back)
            s.waiting = wait(legs)
            n["inputs"] += 1
            steps = r.next_steps(view(), real, s.waiting, back)
            for leg in [int(x.split()[2]) for x in steps if x.startswith("power reboot ")]:
                m.set(state, legs, back)
                s.waiting = wait(legs)
                assert execute(leg, back) == "accepted", (state, legs, back, leg)
                n["steps, nothing changed: accepted"] += 1
                rest = tuple(i for i in legs if i != leg)
                other = tuple(i for i in back if i != leg)
                on = tuple("on" if i == leg else "off" for i in range(6))
                changes = [("lifted", f"{x}", (), None, dict(state=x, unread=(), back=())) for x in ("off", "fault", "stopped", "on")]
                changes += [("silent", "this leg", legs, legs, dict(state=state, unread=legs, back=other))]
                changes += [("silent", "every leg", legs, legs, dict(state=state, unread=legs, back=()))]
                changes += [("state", x, legs, legs, dict(state=x, unread=legs, back=back)) for x in POWER_STATES if x != state]
                changes += [("state", "the leg's drive came on", legs, legs, dict(state=state, unread=legs, back=back, drives=on))]
                changes += [("state", "the leg reads, others wait", rest, rest, dict(state=state, unread=rest, back=other))] if rest else []
                changes += [("state", "supply off", legs, legs, dict(state="off", unread=legs, back=back, motor="off"))]
                changes += [("state", "link lost", legs, legs, dict(state=state, unread=legs, back=back, lost="cable out"))]
                for kind, what, _, w, now in changes:
                    m.set(**now)
                    s.waiting = wait(w)
                    offered = leg in r.can_all(view(), real, s.waiting, m.st.back)["reboot"]["legs"]
                    did = execute(leg, back)
                    n[kind, "executed"] += 1
                    if offered:  # (the change left it right: off <-> fault)
                        n[kind, "still offered", did] += 1
                    else:
                        n[kind, "stale", "accepted" if did == "accepted" else "refused by the " + did.split(":")[0]] += 1
                        codes[kind, what] = codes.get((kind, what), Counter())
                        codes[kind, what][did] += 1
for k, c in sorted(n.items(), key=str):
    print(k, c)
print("-- stale steps, by what changed")
for (kind, what), c in codes.items():
    print(f"{kind:7} {what:28} {dict(c)}")
bad = sum(c for k, c in n.items() if k[-1] == "accepted" and "stale" in k)
print("STALE ACCEPTED", bad)
sys.exit(1 if bad else 0)
