import json,sys,collections; S=sys.argv[1]
R=[json.loads(l) for f in ("sets","more") for l in open(f"{S}/{f}.jsonl")]
def key(r): return tuple(str(r.get(k)) for k in ("set","test","seed","host","gap","kicks","jump","truth","ctl"))
d=collections.defaultdict(dict)
for r in R: d[key(r)][r["engine"]]=r
for st in ("clean","late1","late2","any","camgap","random"):
    for other in ("base","main"):
        p=[(v["tip"],v[other]) for k,v in d.items() if k[0]==st and "tip" in v and other in v and "read" in v["tip"] and "read" in v[other]]
        if p: print(f"{st:7} tip vs {other:4} pairs {len(p):3}: at the rail {sum(a['rail']>0 for a,_ in p)} / {sum(b['rail']>0 for _,b in p)}; median F off {sorted(a['off'] for a,_ in p if a['off']>0)[len([1 for a,_ in p if a['off']>0])//2] if any(a['off']>0 for a,_ in p) else 0} / {sorted(b['off'] for _,b in p if b['off']>0)[len([1 for _,b in p if b['off']>0])//2] if any(b['off']>0 for _,b in p) else 0}")
bad=[r for r in R if r.get("set") in("random",) and r["engine"]=="tip"]
for ks in (0,100,200,300): 
    v=[r for r in bad if r["kicks"]==ks]; b=[r for r in R if r["set"]=="random" and r["engine"]=="base" and r["kicks"]==ks]; print("kicks",ks,"rail tip",sum(r["rail"]>0 for r in v),"/",len(v),"base",sum(r["rail"]>0 for r in b),"/",len(b))
