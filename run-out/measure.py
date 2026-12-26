"""On a private served emulator, with synthetic camd arrival times. Run in a disposable cloud checkout."""
import os, sys, time, subprocess, sysconfig, ctypes, json, random
from collections import deque
from dataclasses import replace
from pathlib import Path
import numpy as np

OUT = Path(os.environ['OUT']).resolve()
SCALE = float(os.environ.get('BEAT_SCALE','0.14'))
PERF = time.perf_counter_ns
CPU = time.thread_time_ns

# Sample the rt-sync thread's GIL flag from a native observer in the very same interpreter.
CSRC = r"""
#include <Python.h>
#include <stdatomic.h>
#include <pthread.h>
#include <time.h>
#include <assert.h>
static PyThreadState *rt;
static atomic_int stop, samples, held;
static pthread_t th;
static void *count(void *unused){
    unsigned int seed=91;
    while (!atomic_load(&stop)){
        struct timespec ts={0,90000+rand_r(&seed)%130000};
        nanosleep(&ts,NULL);
        __typeof__(rt->_status) f;
        __atomic_load(&rt->_status,&f,__ATOMIC_RELAXED);
        if(f.holds_gil) atomic_fetch_add(&held,1);
        atomic_fetch_add(&samples,1);
    }
    return NULL;
}
int begin(void){
    rt=PyThreadState_Get();
    if(!rt->_status.holds_gil) return -1;
    return pthread_create(&th,NULL,count,NULL);
}
void finish(void){atomic_store(&stop,1);pthread_join(th,NULL);}
int total(void){return atomic_load(&samples);}
int occupied(void){return atomic_load(&held);}
"""
def sample_gil():
    d=Path(os.environ['SP2_STATE_DIR'])
    path=d/'sample.so'
    subprocess.run(['cc','-x','c','-fPIC','-shared','-O2','-pthread','-I'+sysconfig.get_path('include'),'-','-o',str(path)],input=CSRC,text=True,check=True)
    return ctypes.PyDLL(str(path))

def serve(rate,seed):
    from host.emu import emucam, process
    original=process._child_args
    def synth(*a,**kwargs):
        args=original(*a,**kwargs)
        assert args[1:3]==['-m','host.emu.emulator']
        return [args[0],str(Path(__file__).resolve()),'synthetic']+args[3:]
    process._child_args=synth
    from host.served import rtrun
    from host.served.orders import Orders
    from host.session import heard
    from evals.agentbench import hub
    sample = sample_gil() if os.environ.get('PROFILE') else None
    oldloop=rtrun.RtRunner._loop
    def monitor(r):
        if sample:
            assert sample.begin()==0
        try:
            oldloop(r)
        finally:
            if sample: sample.finish()
    rtrun.RtRunner._loop=monitor
    batch=(0,0.,0.,0.)
    class Source(emucam.EmuCam):
        phase='live'
        open_error=None
        def __init__(self,*a,**kw):
            super().__init__(*a,**kw)
            self.came=self
            self.pending=deque()
            self.grid=None
            self.rand=random.Random(49+seed)
            self.timer=random.Random(133+seed)
        def acquire(self): pass
        def release(self): pass
        def receive(self):
            for f in super().update():
                if np.isfinite(f.t):
                    delay=.008 + self.rand.uniform(-.0016,.0016)
                    self.pending.append(replace(f,ready=f.ready+delay))
        def wait(self,timeout):
            now=self.now()
            if rate>0:   # rate sweep on the parent only, in the link time of this slowed emulator
                if self.grid is None: self.grid=now
                self.grid+=(1+max(0,int((now-self.grid)*rate)))/rate
                left=self.grid-self.now()
                if left>0: time.sleep(left/SCALE)
                return
            assert rate==0
            deadline=now+timeout+min(.005, self.timer.uniform(0,.010))  # 10 ms waits return at 10..15 ms on macOS
            while not self.pending and self.now()<deadline:
                self.receive()
                if not self.pending: time.sleep(.0003)
            if self.pending and (left:=min(deadline,self.pending[0].ready)-self.now())>0:
                time.sleep(left/SCALE)
        def update(self):
            nonlocal batch
            self.receive()
            now=self.now()
            got=[]
            while self.pending and self.pending[0].ready<=now:
                got.append(self.pending.popleft())
            if got: batch=(batch[0]+len(got),now,got[-1].t,got[-1].ready)
            return got
    emucam.EmuCam=Source
    m0=rtrun.RtRunner.mirror_host
    def start(r):
        r.profile=(PERF(),CPU())
        return m0(r)
    rtrun.RtRunner.mirror_host=start
    ask=heard.ask
    step=Orders.step
    sent=None
    def post(asked,t,pose):
        nonlocal sent
        sent=(t, *pose[3:5])
        ask(asked,t,pose)
    heard.ask=post
    with (Path(os.environ['SP2_STATE_DIR'])/'renew').open('w',buffering=1) as f:
        def end(o):
            nonlocal sent,batch
            sent=None
            step(o)
            cpu,now=CPU(),PERF()
            if sent is not None:
                wall0,cpu0=o._r.profile
                print(sent[0],*batch,(now-wall0)*.001,(cpu-cpu0)*.001,sample.total() if sample else 0,sample.occupied() if sample else 0,*sent[1:],file=f)
                batch=(0,0.,0.,0.)
        Orders.step=end
        hub.main()

def measure(file,log,ball):
    from host.tapes.runlog import RunLog
    from evals import simgap
    from hw.ball import BALLS
    run,doc=RunLog.read_tape(file)
    test=doc.header["meta"]["test"]
    v=test["verdict"]
    print("verdict",json.dumps(v)[:450],flush=True)
    name,tr=simgap.recorded(str(file),BALLS[ball].radius_mm)
    t=tr.tick
    age=run.aim_age_ms[(run.tick_t>=t[0])&(run.tick_t<=t[-1])]
    assert len(age)==len(t) and np.isfinite(age).all()
    k=t[age==0]
    assert len(k)>10
    a=np.loadtxt(log)
    a=a[(a[:,0]>=t[0])&(a[:,0]<t[-1]-.00001)]
    new=a[(a[:,1]>0)&(a[:,0]<=k[-1])]
    s=simgap.signature(tr)
    grid=np.arange(t[0],t[-1],1/200)
    f,p=simgap._spectrum(np.column_stack([np.interp(grid,t,x) for x in tr.tilt.T]),1/200)
    high=[1000*np.sqrt(p[(f>=lo)&(f<hi)].sum()) for lo,hi in [(25,40),(40,58)]]
    def pct(x,q=(50,95)):return np.round(np.percentile(x,list(q)),5).tolist()
    d=np.diff(t)*1e3
    sent=new[:,0]
    first=k[np.searchsorted(k,sent)]
    gaps=1e3*np.diff(k)
    total,held=a[-1,7:9]-a[0,7:9]
    (OUT/'score.json').write_text(json.dumps(dict(t0=test["t0"],program=test["program"],verdict=v))+'\n')
    actual=np.fromfile(log.parent/'contact',dtype='<f8').reshape(-1,11)
    np.savez_compressed(OUT/'data.npz',t=t,tilt=tr.tilt,age=age,asks=a,xy=tr.xy,goal=tr.goal,exp=tr.t,actual=actual,theta=run.theta[(run.tick_t>=t[0])&(run.tick_t<=t[-1])])
    return dict(test=name,n=len(t),max=float(d.max()),tick=pct(d,[50,99,100]),over=doc.end['loop']['overruns'],late=int((d>1.875).sum()),ticks_all_max=float(1e3*np.diff(run.tick_t).max()),passed=v['ok'],void=v.get('void'),why=v.get('fail'),rail=v['rail']['contacts'],sway=s['sway_15_40'],high=high,rms=s['off_mm'],delay=pct(1e3*(sent-new[:,3])),plate_delay=pct(1e3*(first-new[:,3])),wait=pct(1e3*(sent-new[:,4])),frames=len(new),batches=np.bincount(a[:,1].astype(int)).tolist(),exposure=pct(np.diff(new[:,3])*1e3,[5,50,95]),delivery=pct(np.diff(new[:,4])*1e3,[5,50,95,99]),wire=pct((new[:,4]-new[:,3])*1e3),hz=len(a)/(t[-1]-t[0]),rx=len(k)/(t[-1]-t[0]),gaps=pct(gaps,[5,50,95,99]),sd=float(np.std(gaps)),interval=pct(np.diff(a[:,0])*1e3,[5,50,95,99,100]),pass_us=pct(a[:,5],[50,99,100]),new_us=pct(new[:,5],[50,99,100]),cpu_pct=float(a[:,6].sum()*1e-4/(t[-1]-t[0])),gil_pct=float(100*held/total/SCALE) if total else None,gil_wall_pct=float(100*held/total) if total else None,samples=int(total),py=sys.version.split()[0])

def trial(rate,seed,test,ball):
    from evals.agentbench.hub import Hub, free_port
    from evals.servedbalance import build_daemon
    from host.base.rigdata import PARK_POSE
    from host.served.runbundle import tape_file
    build_daemon()
    h=Hub(free_port(),SCALE,('--machine','emu','--truth-ball',ball))
    h.argv[1:3]=[str(Path(__file__).resolve()),'serve',str(rate),str(seed)]
    with h:
        h.do("power","enable")
        h.do("move","--target",",".join(f"{v:g}" for v in PARK_POSE))
        time.sleep(.5/SCALE)
        h.do("sim","place","xy=0,0")
        result=h.cli("mode","balance","--test",test,"--seed",str(seed),"--record","beat"+test,timeout=250)
        file=tape_file("beat"+test,h.state_dir/"tapes")
        if not file.is_file():raise RuntimeError((str(result)[:600],(h.state_dir/'hub.log').read_text()[-2500:]))
        row=dict(rate=rate,ball=ball,seed=seed,scale=SCALE,**measure(file,h.state_dir/'renew',ball))
        print(json.dumps(row,allow_nan=False),flush=True)
        (OUT/'metrics.json').write_text(json.dumps(row,allow_nan=False)+'\n')
if __name__=='__main__':
    if sys.argv[1]=='synthetic':
        import runpy
        sys.argv.pop(1)
        from plant.sensor import Sensor
        from plant import rolling
        import struct
        expose=Sensor._expose
        contact=(Path(os.environ['SP2_STATE_DIR'])/'contact').open('wb',buffering=0)
        def observe(self,t):
            f=expose(self,t)
            p=self.plant
            if p.placed and p.ball is not None:
                R,_=p.plate_frame()
                v=p.ball_state()['vel']
                contact.write(struct.pack("<11d",t,f.t,*f.truth[:2],*v[:2],*R[2,:],p.hits[rolling.STATE],p.hits[rolling.AGE]))
            return f
        Sensor._expose=observe
        told=Sensor._told
        def transfer(self,t):
            ready,exposure=told(self,t)
            # Send internally one USB transfer early, released in Source at the original ready time plus jitter.
            return ready-.008, exposure
        Sensor._told=transfer
        runpy.run_module('host.emu.emulator',run_name='__main__')
    elif sys.argv[1]=='serve':
        _,_,hz,sd,*rest=sys.argv
        assert rest[rest.index('--machine')+1]=='emu' and rest.count('--machine')==1
        sys.argv[1:]=rest
        serve(int(hz),int(sd))
    else:
        trial(int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4])
