from collections import Counter
import numpy as np,time,hashlib
from host.base.rate import HOST_HZ
from evals import machines
from evals.ballenv import BallEnv, DECISION_S
from evals.balltests import Machine
from control.balancer import Balancer
from host.session import simtrial
from statistics import median
def fingerprint(x):
    return hashlib.sha256(np.asarray(x).tobytes()).hexdigest()[:24]
def report(label):
    diff=Counter(np.rint(1e6*np.diff(called)).astype(int).tolist())
    print(label,'first_last',called[0],called[-1],'dt_us',diff.most_common(5),'n',len(called),flush=True)
    called.clear()
called=[]
original=Balancer.__call__
def ask(self, t, state):
    called.append(t)
    return original(self,t,state)
Balancer.__call__=ask
_,log,_ = Machine("tennis","tennis","","").play("G1",3,drawn=machines.measured("tennis",3))
report('quick')
print('quick','zero/started',log['t0'],log['began'],'cmd',fingerprint(log['cmd']),'xy',fingerprint(log['pos']),flush=True)
def run(decision_s=DECISION_S):
    env=BallEnv("G1", ball="tennis", truth="tennis", draw=machines.measured, episode_s=3.,decision_s=decision_s)
    try:
        t=time.perf_counter()
        obs,i=env.reset(seed=3)
        begin=time.perf_counter()
        start=i["elapsed_s"]
        initial=fingerprint(obs)
        priv=fingerprint(i['privileged'])
        n=0
        while True:
            _,_,term,trunc,info=env.step(np.zeros(2))
            n+=1
            if n==1:first=info['elapsed_s']
            if term or trunc:break
        end=time.perf_counter()
        print('episode',start,first,info['elapsed_s'],n,'init',initial,priv,'sight',fingerprint(info['sightings']),'reset_s',round(begin-t,4),'total_s',round(end-t,4),flush=True)
        return begin-t,end-t
    finally:
        env.close()
run()
report('train')
Balancer.__call__=original
# Make the old assembly order the control on the same CPU (both use the standard decision interval).
assemble=simtrial.assemble
def legacy(*args,**kwargs):
    kwargs['eager']=False
    sim=assemble(*args,**kwargs)
    sim.machine.boot()
    return sim
for i in [0,1,1,0,0,1,1,0]:
    print('wall','after' if i else 'before',end=' ')
    simtrial.assemble=assemble if i else legacy
    run()
simtrial.assemble=assemble
run(1/HOST_HZ)
