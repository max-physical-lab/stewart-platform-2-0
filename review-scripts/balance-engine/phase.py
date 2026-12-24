# one late frame, or two or three in a row, at each of 24 phases of the lap (F6: 1.8 s) or after a push (H6); and a camera gap of 100 ms there
import sys,json,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
def go(a):
    test,n,dt,tau,e=a
    o=J.run(e,test,seed=3,secs=7.0 if test=="H6" else 9.0,late_at=(tau,n,dt)); return a,o
jobs=[(t,n,dt,round((1.8 if t=="H6" else 5.0)+k*(1.8/12),3),"tip") for t in ("F6","H6") for n,dt in ((0,.00125),(1,.0249),(2,.0249),(1,.06),(2,.06),(3,.0249)) for k in range(12)]
if __name__=="__main__":
    out={}
    with Pool(4) as p:
        for a,o in p.imap_unordered(go,jobs,chunksize=2): out.setdefault(a[:3],[]).append((o["read"],o["stride"],o["speed"],o["trips"],o["exits"],o["short"],o["unver"],a[3],o["ended"]))
    for k in sorted(out):
        v=out[k]; w=max(v); print(k,"worst read %.0f at tau %.2f; stride %.2f; speed %.1f"%(w[0],w[7],max(x[1] for x in v),max(x[2] for x in v)),"trips/exits/short/unver",[int(sum(x[i] for x in v)) for i in (3,4,5,6)],{x[8] for x in v})
