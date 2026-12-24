import sys,json,time,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
rng=np.random.default_rng(5)
jobs=[]
for t in ("G1","G4","G6","H1","H3","H6","F1","F5","F6"):
    for s in range(2): jobs.append(("clean",dict(engine="tip",test=t,seed=600+s)))
for t in ("G6","H6","F6"):
    for s in range(6): jobs.append((("late1","late2","any")[s%3],dict(engine="tip",test=t,seed=620+s,spacing=("late1","late2","any")[s%3],host=("grid","gap")[s%2],gap=.1,gaps=s%2)))
for s in range(6): jobs.append(("again",dict(engine="tip",test=("F6","H6","G6")[s%3],seed=640+s,trials=3,secs=5.0)))
for s in range(8): jobs.append(("stop",dict(engine="tip",test=("F6","H6")[s%2],seed=660+s,stop_at=1.0+s*.9,spacing="late1")))
def go(j):
    t=time.time()
    try: o=J.run(**j[1])
    except Exception as x: o=dict(j[1],ended="ERROR "+repr(x)[:300])
    return dict(o,set=j[0],wall=round(time.time()-t,1))
if __name__=="__main__":
    r=np.random.default_rng(1); r.shuffle(jobs)
    with Pool(4) as p, open(S+"/new.jsonl","w") as f:
        for o in p.imap_unordered(go,jobs): f.write(json.dumps(o,default=float)+"\n"); f.flush()
    print("DONE",len(jobs))
