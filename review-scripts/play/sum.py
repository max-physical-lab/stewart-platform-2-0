import sys,json
from collections import defaultdict
g=defaultdict(list)
for l in open(sys.argv[1]):
    d=json.loads(l)
    if "error" in d: print("ERROR",d["job"],d["error"][-500:]); continue
    g[d["job"][0],d["job"][1]].append(d)
for k in sorted(g,key=lambda k:(k[1],int(k[0][1:]))):
    v=g[k]; m=lambda n:max(x[n] for x in v)
    late=[round((p-q)*1e3,1) for x in v for p,q in zip(x["pushed"],x["kicks"])]
    print(*k,"n",len(v),"ok",sum(x.get("ok",0) for x in v),"tilt %.2f rate %.3f acc %.2f/%.2f ustep %.0f sat %.2f v %.0f a %.0f over %d"%tuple(m(n) for n in("tilt","rate","acc_regular","acc_all","u_step","sat_s","crank_v","crank_a","crank_over")),
      "rests",[x["final"]["rests"] for x in v],"r",[round(x["final"]["r"]) for x in v],"v",round(max(x["final"]["v"] for x in v),1),"rms",[x["path"]["rms_mm"] for x in v if x.get("path")],"max",[x["path"]["max_mm"] for x in v if x.get("path")],"told",[len(x["pushed"]) for x in v] if any(x["kicks"] for x in v) else "", "late ms",max(late,default=""))
