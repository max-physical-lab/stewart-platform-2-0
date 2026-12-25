"""Follow `next` over an unchanged input: every hub-refused step it names, and every input where its first step is refused twice (a loop)."""
from collections import Counter
from host.base.refused import Refused
from host.safety import powerrules as r
from host.served.realreprobe import Waiting, refuse_while_waiting
from host.served.realturn import next_commands

real = r.Ctx("real")
def hub(w, v, step, back):
    """What Session.power_rules does with the step as the CLI sends it: the refusal's code, or None."""
    words = step.split()
    if words[0] != "power" or words[1] == "motor": return None
    leg = int(words[2]) if words[1] == "reboot" else None
    try:
        refuse_while_waiting(r.effective_waiting(v, w), words[1], leg=leg, back=back, reads_all=v.reads_all)
        r.check(words[1], v, r.Ctx("real", leg=leg))
    except Refused as e:
        return e.code
    return None

n = Counter(); shown = 0; empty = Counter()
for state in ("off", "fault"):
    for missing in range(1, 64):
        legs = tuple(i for i in range(6) if missing >> i & 1)
        v = r.View(state=state, drives=("off",) * 6, qok=63 ^ missing, unread=legs, motor="on")
        w = Waiting(list(legs), "no encoder read", None, True)
        for bits in range(64):
            if bits & ~missing: continue
            back = tuple(i for i in legs if bits >> i & 1)
            n[state, "inputs"] += 1
            ask = lambda: next_commands(r.next_steps(v, real, w, back), {"next": []}, back)
            raw = r.next_steps(v, real, w, back)
            n[state, "next_steps names a refused step"] += any(hub(w, v, s, back) for s in raw)
            n[state, "frame next names a refused step"] += any(hub(w, v, s, back) for s in ask())
            first, rounds = None, []
            for _ in range(3):   # ask, send the first step, ask again over the same input
                steps = r.next_steps(v, real, w, back)
                if not steps: break
                rounds.append((steps[0], hub(w, v, steps[0], back)))
            loop = len(rounds) == 3 and len({s for s, _ in rounds}) == 1 and all(c for _, c in rounds)
            n[state, "first step refused 3 of 3 times, still first"] += loop
            if not raw:
                empty[state] += 1
                c = r.can_all(v, real, w, back)
                assert not back and "the host looks again by itself" in c["reboot"]["message"] and c["stop"]["ok"]
            stop = r.can_all(v, real, w, back)["stop"]["ok"] and r.verdict("stop", v, real).ok
            n[state, "stop usable"] += stop
            if state == "off" and legs == (0, 2): print("CASE", "back", back, "next", raw, "hub", [hub(w, v, s, back) for s in raw])
for k, c in sorted(n.items()): print(k, c)
print("no step named (all of them with no drive back, wait said):", dict(empty))
