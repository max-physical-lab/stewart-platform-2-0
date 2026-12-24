import sys,json,time,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
rng=np.random.default_rng(5)
jobs=[]
for e in ("tip","base","main"):
    r=np.random.default_rng(5)
    n=lambda a,b: a if e=="tip" else b
    for test in ("G1","G3","G4","G5","G6","H1","H3","H6","F1","F3","F5","F6"):
        for s in range(n(3,1)): jobs.append(("clean",dict(engine=e,test=test,seed=s)))
    for sp in ("late1","late2","any"):
        for test in ("G6","H6","F6","F5"):
            for s in range(n(8,2)): jobs.append((sp,dict(engine=e,test=test,seed=20+s,spacing=sp,host=("grid","rand","gap")[s%3])))
    for test in ("G6","H6","F6"):
        for s in range(n(10,3)): jobs.append(("camgap",dict(engine=e,test=test,seed=40+s,gap=(.1,.1,.2,.4)[s%4],gaps=1,spacing=("grid","late1")[s%2])))
    for s in range(n(60,15)):
        jobs.append(("random",dict(engine=e,test="X",seed=60+s,jump=(float(r.uniform(.05,.4)),float(r.uniform(.5,2))),kicks=float(r.choice([0,100,200,300])),spacing=str(r.choice(["grid","late1","late2","any"])),host=str(r.choice(["grid","rand","gap"])),gap=.1,gaps=int(r.integers(2)),truth=str(r.choice(["tennis","golf","pingpong"])),secs=16.0)))
    for s in range(n(60,15)):
        jobs.append(("stop",dict(engine=e,test=str(r.choice(["F6","F6","F5","H6","G6","G5"])),seed=200+s,stop_at=float(r.uniform(.1,9)),spacing=str(r.choice(["grid","late1","late2","any"])))))
def go(j):
    t=time.time()
    try: o=J.run(**j[1])
    except Exception as x: o=dict(j[1],ended="ERROR "+repr(x)[:300])
    return dict(o,set=j[0],wall=round(time.time()-t,1))
if __name__=="__main__":
    r=np.random.default_rng(1); r.shuffle(jobs)
    with Pool(4) as p, open(S+"/sets.jsonl","w") as f:
        for o in p.imap_unordered(go,jobs): f.write(json.dumps(o,default=float)+"\n"); f.flush()
    print("DONE",len(jobs))
