"""The recovery matrix of evidence/stewart-3071d8a7c.md#reboot, unchanged (SHA-256 40253e8398c2570b… of the first run's file): every set of
missing legs × every set of them whose drive answers again × off and fault. `next`'s legs, `can_all`'s legs and the legs the hub's own wait
lets through must be the same."""
from host.safety import powerrules as r
from host.served.realreprobe import Waiting,refuse_while_waiting
from host.base.refused import Refused
from collections import Counter
real=r.Ctx("real")
counter=Counter()
for state in ("off","fault"):
    for missing in range(1,64):
        legs=tuple(i for i in range(6) if missing>>i&1)
        v=r.View(state=state,drives=("off",)*6,qok=63^missing,unread=legs,motor="on")
        w=Waiting(list(legs),"no encoder read",None,True)
        for bits in range(64):
            if bits & ~missing:continue
            back=tuple(i for i in legs if bits>>i&1)
            can=r.can_all(v,real,w,back)
            steps=r.next_steps(v,real,w,back)
            suggested=[int(s.split()[2]) for s in steps if s.startswith('power reboot ')]
            allowed=[]
            for leg in legs:
                try:refuse_while_waiting(w,'reboot',leg=leg,back=back,reads_all=v.reads_all)
                except Refused:continue
                allowed.append(leg)
            assert can['stop']['ok'] and r.verdict('stop',v,real).ok
            counter[state,'all']+=1
            if can['reboot']['legs']!=allowed:counter[state,'can']+=1
            if suggested!=allowed:counter[state,'next']+=1
            if missing==5 and state=='off':print('SAMPLE',state,legs,back,can['reboot']['legs'],steps,allowed)
print(counter)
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
