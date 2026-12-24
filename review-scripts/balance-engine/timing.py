import sys,subprocess,struct,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
class Rec(J.Engine):
    buf=None
    def step(self,op,pose,dt): Rec.buf+=struct.pack("<8d",op,*pose,dt); return super().step(op,pose,dt)
J.Engine=Rec
for name,kw in {"F6":dict(test="F6",seed=1,secs=6),"F6 any":dict(test="F6",seed=1,secs=6,spacing="any"),"H6":dict(test="H6",seed=1,secs=6),"jumps":dict(test="X",seed=62,jump=(.05,.2),kicks=200,secs=6,spacing="any")}.items():
    Rec.buf=struct.pack("<13d",*J.HOME[:3],*J.PIVOT,J.CAP,*J.HOME); J.run("tip",**kw)
    for v in ("tipT","baseT"):
        al=[]
        for i in range(5):
            subprocess.run([f"{S}/br_{v}/target/release/engbridge",str(J.REPO/"rtcore/testdata/balance_stream.json"),f"{S}/ns.bin"],input=Rec.buf,stdout=subprocess.DEVNULL)
            al.append(np.fromfile(f"{S}/ns.bin","<u8"))
        m=np.min(al,axis=0)/1e3; print(f"{name:7}{v:6} us/tick p50 {np.median(m):.0f} p99 {np.percentile(m,99):.0f} p99.9 {np.percentile(m,99.9):.0f} max {m.max():.0f} at tick {m.argmax()}")
