import sys,json,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
jobs=[]
r=np.random.default_rng(5); 
for s in range(60):
    kw=dict(test="X",seed=60+s,jump=(float(r.uniform(.05,.4)),float(r.uniform(.5,2))),kicks=float(r.choice([0,100,200,300])),spacing=str(r.choice(["grid","late1","late2","any"])),host=str(r.choice(["grid","rand","gap"])),gap=.1,gaps=int(r.integers(2)),truth=str(r.choice(["tennis","golf","pingpong"])),secs=16.0)
    if s>=15: jobs.append(("random",dict(engine="base",**kw)))
for s in range(12): jobs.append(("again",dict(engine="tip",test=("F6","H6","G6")[s%3],seed=400+s,trials=3,secs=6.0,spacing=("late1","any")[s%2])))
for s in range(16): jobs.append(("ctl",dict(engine=("tip","base")[s//8],test=("H6","G6","F6","X")[s%4],seed=500+s%8,secs=10.0,ctl={"share":(.1,.3)[s%8//4]},spacing="late1",**(dict(jump=(.3,1.),kicks=200.) if s%4==3 else {}))))
def go(j):
    try: o=J.run(**j[1])
    except Exception as x: o=dict(j[1],ended="ERROR "+repr(x)[:300])
    return dict(o,set=j[0])
if __name__=="__main__":
    with Pool(4) as p, open(S+"/more.jsonl","w") as f:
        for o in p.imap_unordered(go,jobs): f.write(json.dumps(o,default=float)+"\n"); f.flush()
    print("DONE")
