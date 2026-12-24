import sys,json
from collections import defaultdict
R=[json.loads(l) for l in open(sys.argv[1])]; E=[r for r in R if "error" in r]; R=[r for r in R if "error" not in r]
print(len(R),"runs",len(E),"errors",[e["error"][-300:] for e in E[:2]], "not started",sum(not r["started"] for r in R))
m=lambda n,x:max(r[n] for r in x)
g=defaultdict(list)
for r in R: g[r["kind"]].append(r)
for k,x in [("all",R),*g.items()]:
    print(k,len(x),"tilt %.4f rate %.6f acc_reg %.3f acc_all %.3f crank_a %.0f v %.1f rail_s %.1f sat_s %.2f max_dt %.3f"%tuple(m(n,x) for n in("tilt","rate","acc_reg","acc_all","crank_a","crank_v","rail_s","sat_s","max_dt")), "unlevelled",sum(not r["levelled"] for r in x),"end_r>40:",sum(r["end_r"]>40 for r in x),"took max",m("took",[r for r in x if r["took"] is not None]))
K=[r for r in R if r["kicks"]]; print("kicks: wrong",sum(not r["told_right"] for r in K),"told != all",[(r["seed"],r["kind"],r["s"],r["told"]) for r in K if r["told"]!=r["kicks"]],"late ms",max(r["told_late"] for r in K)*1e3,"early",min(r["told_early"] for r in K))
for r in R:
    if r["end_r"]>40 or not r["levelled"] or r["off_level_mm_s2"]>90: print({k:r[k] for k in("seed","test","kind","s","last","stalls","rail_s","mu","end_r","end_v","off_level_mm_s2","learnt_off","took","levelled")})
