"""`bridge/src/bin/ends.rs` on both trees, side by side. python ends.py [runs] [secs] [which ...]"""
import json,subprocess,sys,collections
from pathlib import Path
S=Path(__file__).resolve().parent; N=int(sys.argv[1]) if len(sys.argv)>1 else 400; T=sys.argv[2] if len(sys.argv)>2 else "10"; W=sys.argv[3:] or ["new","old"]
import os; TAG=os.environ.get("HOST_WAY",""); TAPE="/home/user/new/rtcore/testdata/balance_stream.json"
rows={}
for w in W:
    ps=[subprocess.Popen([S/f"br_{w}/target/release/ends",TAPE,str(i*N//4),str(N//4),T],stdout=open(S/f"ends_{w}{TAG}{i}.jsonl","w")) for i in range(4)]
    assert not any(p.wait() for p in ps); rows[w]=[json.loads(l) for i in range(4) for l in open(S/f"ends_{w}{TAG}{i}.jsonl")]
    v=rows[w]; ev=collections.Counter()
    for x in v: ev.update(x["ev"])
    print(w,len(v),"runs",dict(ev))
    for side in "ab":
        print(" ",{"a":"engine","b":"told"}[side],{k:sum(x[side][k] for x in v) for k in ("trips","refused","exits","outside","short","unver","bout","overflow")},{k:round(max(x[side][k] for x in v),2) for k in ("read","stride","far")})
    print("  apart from the told twin:",collections.Counter(x["apart_after"] for x in v if x["apart_after"]))
    print("  trips:",collections.Counter((x["late"],y.split(" after ")[1][:60]) for x in v for y in x["a"]["why"]).most_common(8))
    by=collections.defaultdict(lambda:[0]*4)
    for x in v:
        for k,c in x["by"].items(): by[k]=[p+q for p,q in zip(by[k],c)]
    print("  after/stream: [ticks outside: engine, told; exits: engine, told]",dict(by))
    print("  runs apart:",[(x["seed"],round(x["apart_t"],3),x["apart_after"],round(x["apart"],2)) for x in v if x["apart_after"]][:14])
