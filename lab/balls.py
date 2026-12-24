import sys
sys.path.insert(0,'lab')
import nb, numpy as np, math
from ballsim import params
law, tests, seeds, truth = sys.argv[1:5]
lo,_,hi=seeds.partition('-')
for s in range(int(lo),int(hi or lo)+1):
    b,w=nb.fast.truth_of(truth,s); P,_=params(b,w); g=nb.GRAV/(1+P[0])
    r=[]
    for t in tests.split(','):
        v=nb.fly("" if law=="-" else law,t,s,truth)
        r.append(f"{t}{'+' if v['ok'] else 'v' if v['void'] else '-'}{'R' if v.get('rail',{}).get('contacts') else ''}{'%.0f'%v['path']['rms_mm'] if v.get('path') and v['path']['rms_mm'] else ''}")
    print(f"{s:3d} k {P[0]:.2f} r {P[1]:.0f} drag {P[3]*g:4.0f} hold {P[2]*g:4.0f} once {P[4]:.2f} give {b.give*1e3:.1f} relief {g*b.relief/1:4.0f} len {b.relief_len*1e3:.1f} | "+" ".join(r))
