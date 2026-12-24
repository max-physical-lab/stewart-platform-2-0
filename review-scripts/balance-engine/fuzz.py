# the engine alone under random words: targets in the cone that move or jump, targets off it (the nudge), holds, stops, new streams said or unsaid in motion, late ticks, silent hosts
import sys,math,json,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
cone=J.TiltCone(J.HOME,J.PIVOT,J.CAP)
def go(a):
    eng,seed=a; r=np.random.default_rng([seed,3]); e=J.Engine(eng,J.HOME); t=e.t; nxt=t; first=True
    sp=("grid","late1","any","huge")[seed%4]; kind=("smooth","jump","edge","nudge")[seed//4%4]
    n=dict(neg=0,back=0,older_than_stream=0,held_age=0,nan_in_stream=0); read=stride=0.; t0=t; said=t; aimed=-1.; streaming=False; mute=0.; k=0; words=0; lastaim=None; oldest=0.; rx=None
    ph=r.uniform(0,6,4); fr=r.uniform(.3,2.5,4); amp=r.uniform(3,14); pose=J.HOME.copy()
    while t-t0<12:
        op=0
        if t>=nxt:
            nxt=max(nxt+.0085,t); x=t
            if t>=mute:
                if r.random()<1/500: mute=t+float(r.choice([.02,.045,.06,.1,.3,1.2]))
                u=r.random()
                if u<1/250: op=int(r.choice([2,4])); streaming=False; first=True; words+=1; nxt=t+float(r.choice([0.,.01,.05,.5]))
                else:
                    if kind=="smooth" or kind=="nudge": rp=amp*np.array([math.sin(fr[0]*x*2+ph[0])+.4*math.sin(fr[1]*5*x),math.sin(fr[2]*x*2+ph[1])+.4*math.sin(fr[3]*5*x)])
                    elif lastaim is None or r.random()<1/25:
                        g=r.uniform(0,2*math.pi); rp=(J.CAP-.01 if kind=="edge" else J.CAP*math.sqrt(r.random()))*np.array([math.cos(g),math.sin(g)]); lastaim=rp
                    else: rp=lastaim
                    h=math.hypot(*rp); rp=rp*min(1,(J.CAP-.01)/max(h,1e-9)); pose=cone.place(np.array([0,0,0,*rp,0.]))
                    if kind=="nudge": 
                        s_=(t%3)-1
                        if 0<s_<1: pose[0]+=6*64*(s_*(1-s_))**3
                    op=1
                    if first or r.random()<1/400: op|=8 if r.random()<.85 else 16; first=False; words+=1; said=t+0
                    streaming=True
        dt=float(r.choice([J.DT]*200+[.0249,.0249,.04,.06,.1])) if sp=="huge" else float(J.SPACE[sp](k,r))
        k+=1
        p,s,o=e.step(op,pose,dt); t+=dt; rx=t if op&1 else rx
        g=o["age"]; read=max(read,o["read"]); stride=max(stride,o["stride"])
        if o["trips"]: break
        if op&6: aimed=-1
        if not math.isnan(g):
            oldest=max(oldest,g); n["neg"]+=g<-1e-12; at=t-g; n["back"]+=at<aimed-1e-9; aimed=max(aimed,at)
            n["held_age"]+=not streaming
        else: n["nan_in_stream"]+=streaming and o["mode"]==2
    er=e.close()
    return dict(engine=eng,seed=seed,sp=sp,kind=kind,read=read,stride=stride,trips=o["trips"],exits=o["exits"],short=o["short"],unver=o["unver"],bout=o["budget_out"],refused=o["refused"],words=words,oldest=oldest,err=er[-160:],**{k_:int(v) for k_,v in n.items()})
if __name__=="__main__":
    N=int(sys.argv[2]); jobs=[("tip",s) for s in range(N)]+[("base",s) for s in range(N//2)]
    with Pool(4) as p: rows=p.map(go,jobs,chunksize=2)
    json.dump(rows,open(S+"/fuzz.json","w"),default=float)
    for eng in ("tip","base"):
        for sp in ("grid","late1","any","huge"):
            v=[x for x in rows if x["engine"]==eng and x["sp"]==sp]
            print(eng,sp,len(v),"read %.0f stride %.2f oldest %.2f"%(max(x["read"] for x in v),max(x["stride"] for x in v),max(x["oldest"] for x in v)),{k:sum(x[k] for x in v) for k in ("trips","exits","short","unver","bout","refused","words","neg","back","held_age","nan_in_stream")})
    for x in rows:
        if x["trips"] or x["exits"] or x["neg"] or x["back"] or x["short"]: print({k:x[k] for k in ("engine","seed","sp","kind","trips","exits","short","unver","neg","back","err")})
