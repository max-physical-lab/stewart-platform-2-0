"""throw-away: which voided runs tell their page nothing"""
import collections
import tests.stopbench as sb
import tests.test_stop_rule as t
machine = t.machine
def test_told(machine):
    for name, act in t.ACTS.items():
        alone = machine(act); print("==", name, "alone says to its page", [(m["type"], str(m.get("why") or m.get("text") or "")[:60]) for m in alone.said if m.get("to") == sb.PAGE][-3:])
        c = collections.Counter()
        for how in act.stops:
            for mo in alone.sites:
                b = machine(act, alone.done, mo, how)
                did = any(sb.acting(*w) for w in b.daemon.words[b.begun:]) or bool(b.asked and "stream" in name or "target" in b.asked) or b.kept() != b.before
                r = [m for m in b.said if m.get("to") == sb.PAGE and m["type"] == "refused"]
                c[(how, "acted" if did else "nothing done", str(r[-1].get("why"))[:70] if r else "TOLD NOTHING " + str([m["type"] for m in b.said if m["type"] not in ("state", "tick")][-4:]))] += 1
        for k, n in sorted(c.items()): print("   ", n, *k)
