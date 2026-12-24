"""Random paths with handlings; for each that passes the new check: the check's most against a grid 50x finer."""
import sys, math, random, numpy as np; sys.path.insert(0,'.')
from concurrent.futures import ProcessPoolExecutor
from control.reference import path, asks, check, Path, OVER_S, SHAPES
CAP,REACH=2252.0,100.0
def make(rng,cls):
    dur=rng.choice([6.,9.,14.]); ramp=rng.choice([rng.uniform(.04,.5),rng.uniform(.5,dur/2),dur/2]) if cls!='tinyramp' else 10**rng.uniform(-4,-1.4)
    size=rng.uniform(1,100) if cls!='short' else 10**rng.uniform(-1,1.6)
    c=lambda: path(rng.choice(list(SHAPES)),size*rng.uniform(.3,1),10**rng.uniform(-.1,1),ramp,dur,rng.randrange(99),rng.uniform(0,6.28))
    p=c(); n=rng.randint(1,5)
    base=rng.uniform(0,dur)
    for _ in range(n):
        at={'edge':rng.choice([0.,dur,rng.uniform(0,.1),dur-rng.uniform(0,.1)]),'overlap':min(dur,base+rng.uniform(0,.1))}.get(cls,rng.uniform(0,dur))
        over=OVER_S*rng.choice([1,1.01,1.5,3]) if cls in('short','overlap') else 10**rng.uniform(math.log10(OVER_S),.5)
        d=rng.choice(['back','stop','change','kick'])
        if d=='back': p=p.back(at,over)
        elif d=='stop': p=p.stop(at,min(dur,at+rng.uniform(0,2)),over)
        elif d=='change': q=c(); p=p.change(at,over,q.terms,q.lap)
        else: v=10**rng.uniform(0,2.6); b=rng.uniform(0,6.28); p=p.kick(at,over,v*math.cos(b),v*math.sin(b))
    return p
def fine(p):
    g=4e-5; hot={0.,p.duration}
    r=a=0.
    for t in np.array_split(np.arange(0,p.duration+g,g),30):
        x,_,y=p.at(t); r=max(r,np.hypot(*x.T).max()); a=max(a,np.hypot(*y.T).max())
    return r,a
def job(x):
    cls,s=x; rng=random.Random(f'{cls}{s}')
    for tries in range(400):
        p=make(rng,cls); m=asks(p)
        if round(m['reach'],2)<=REACH and round(m['accel'],2)<=CAP: break
    else: return cls,s,None
    r,a=fine(p); return cls,s,(m['reach'],r,m['accel'],a)
if __name__=='__main__':
    N=int(sys.argv[1]); J=[(c,s) for c in ('any','edge','overlap','short','tinyramp') for s in range(N)]
    out={}
    with ProcessPoolExecutor(4) as ex:
        for c,s,v in ex.map(job,J,chunksize=8): out.setdefault(c,[]).append((s,v))
    for c,rows in out.items():
        ok=[(s,*v) for s,v in rows if v]
        w=max(ok,key=lambda x:x[4]/max(x[3],1e-9)); q=max(ok,key=lambda x:x[4]-CAP); z=max(ok,key=lambda x:x[2]-x[1])
        print(c,len(ok),'pass; worst a ratio %.4f (check %.0f true %.0f seed %d)'%(w[4]/w[3],w[3],w[4],w[0]),'; true over cap in %d, worst %.0f (seed %d)'%(sum(x[4]>CAP+.01 for x in ok),q[4],q[0]),'; reach worst +%.3f true max %.3f'%(z[2]-z[1],max(x[2] for x in ok)))
