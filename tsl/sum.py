import json,sys
from collections import defaultdict
R=[json.loads(x) for f in sys.argv[1:] for x in open(f)]
print(len(R),"runs, trips",sum(bool(r["trip"]) for r in R))
for keys in (("space","law"),("ticks","law"),("ball","law"),("trim","law"),("law",)):
    g=defaultdict(list)
    for r in R: g[tuple(r[k] for k in keys)].append(r)
    for k in sorted(g,key=str):
        v=g[k]; m=lambda f:max(r.get(f,0) or 0 for r in v); s=lambda f:sum(r[f] for r in v)
        print(*k,"| n",len(v),"| a %.0f a2 %.0f >3k %.2f%% >4k %.3f%% | stride %.3f +ramps %.3f v %.1f | limited %.2f%% tail %d short %d unver %d exits %d | off %.2f, >0.5deg %.1f%% of time | lag max %.0f mean %.1f ms (free %.1f) | belt %.0f 999 %.0f 5ms %.0f 999 %.0f 10ms %.0f | err %.1f rpm %.0f gyro %.2f law_a %.0f law_v %.1f"%(m("a"),m("a2"),100*sum(r["over3"]*r["ticksn"] for r in v)/s("ticksn"),100*sum(r["over4"]*r["ticksn"] for r in v)/s("ticksn"),m("stride"),m("stride2"),m("v"),100*s("limited")/s("ticksn"),s("tail"),s("short"),s("unver"),s("exits"),m("behind_ideal"),100*s("clip_s")/s("secs"),1e3*m("lag"),1e3*sum(r["lag"] for r in v)/len(v),1e3*sum(r["lag_ideal"] for r in v)/len(v),m("belt"),m("belt999"),m("belt5"),m("belt5_999"),m("belt10"),m("err"),m("rpm"),m("gyro"),m("law_a"),m("law_v")))
