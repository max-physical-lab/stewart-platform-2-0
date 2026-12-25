"""Does a suggested reboot need its drive to answer? The matrix's 1,456 inputs (matrix.py), once with the turn wait and once without: the legs
`next` names, and the legs the hub's own path lets through, that are not among the drives that answer. `python …/silent_rules.py`."""

from collections import Counter

from host.base.refused import Refused
from host.safety import powerrules as r
from host.served.realreprobe import Waiting, refuse_while_waiting

REAL = r.Ctx("real")
n: Counter = Counter()
for state in ("off", "fault"):
    for missing in range(1, 64):
        legs = tuple(i for i in range(6) if missing >> i & 1)
        v = r.View(state=state, drives=("off",) * 6, qok=63 ^ missing, unread=legs, motor="on")
        for bits in (b for b in range(64) if not b & ~missing):
            back = tuple(i for i in legs if bits >> i & 1)
            for name, w in (("wait", Waiting(list(legs), "no encoder read", None, True)), ("no wait", None)):
                named = [int(s.split()[2]) for s in r.next_steps(v, REAL, w, back) if s.startswith("power reboot ")]
                silent = [i for i in named if i not in back]
                n[name, "inputs"] += 1
                n[name, "inputs that name a silent leg"] += bool(silent)
                n[name, "steps"] += len(named)
                n[name, "steps for a silent leg"] += len(silent)
                for leg in silent:
                    try:
                        refuse_while_waiting(w, "reboot", leg=leg, back=back, reads_all=v.reads_all)
                        r.check("reboot", v, r.Ctx("real", leg=leg))
                        n[name, "of them the hub lets through"] += 1
                    except Refused:
                        pass
for k, x in sorted(n.items()):
    print(*k, x)
