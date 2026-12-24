# the law's own shaper held at its cap while what it wants turns round the edge, or jumps: how old does the followed command get, how long past the margin
import sys,math,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
from hw.ballsample import resolve
def go(a):
    eng,kind,f,sp=a; r=np.random.default_rng(1)
    b=resolve("tennis"); law=J.law_of(b.k); cone=J.TiltCone(J.HOME,J.PIVOT,J.CAP); m=J.loop_margin(law.K,law.omega,law.lag).max_command_age_s
    ang=(lambda t:2*math.pi*f*t) if kind=="turn" else (lambda t:2.399*int(t*f)*(1+int(t*f)))
    law._want=lambda t,est: law.a_cap*np.array([math.cos(ang(t)),math.sin(ang(t))])
    e=J.Engine(eng,J.HOME); t=e.t; op=8; nxt=t; age=read=stride=0; past=run=0; k=0; ages=[]
    while t<6:
        o1=0
        if t>=nxt: last=cone.place(J.HOME+law(t,{"ok":True,"pos":np.zeros(2),"vel":np.zeros(2),"bias":np.zeros(2)})); o1=1|op; op=0; nxt=max(nxt+.0085,t)
        dt=float(J.SPACE[sp](k,r)); k+=1
        p,s,o=e.step(o1,last,dt); t+=dt; g=o["age"]; ages.append(g); run=run+dt if g>m else 0; past=max(past,run); read=max(read,o["read"]); stride=max(stride,o["stride"])
    e.close(); return a,"age p99 %.1f max %.1f ms, longest past the margin %.3f s, read %.0f stride %.2f exits %d trips %d short %d"%(1e3*np.nanpercentile(ages,99),1e3*np.nanmax(ages),past,read,stride,o["exits"],o["trips"],o["short"]+o["unver"])
jobs=[("tip",k,f,sp) for k,fs in (("turn",(.2,.4,.7,1.,2.,4.)),("jump",(2.,4.,8.))) for f in fs for sp in ("grid","late1","any")]
if __name__=="__main__":
    with Pool(4) as p:
        for r in p.imap(go,jobs): print(*r)
