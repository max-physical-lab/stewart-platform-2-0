"""The ball of plant/rolling.py on a plate that is only a slope, in numba: mm, s. For quick comparisons of laws; the judge is the full simulator."""
import math
import numba
import numpy as np
from hw.ball import Ball
from plant import rolling
from plant.rolling import EL, FK, FS, GIVES, LAID, ONCE_S, RELIEF, ROW, W, WAY, constants

AGE_S, AGE_DECADES = 0.036, 4.1  # (plant/rolling.py's literals, aged = log10(1+lain/AGE_S)/AGE_DECADES)

G = 9806.65  # mm/s²
NG = len(GIVES)
# state: x y vx vy | R (9) | on | hold anchor (2) | age | give anchors (2 each)
NS = 4 + 9 + 1 + 2 + 1 + 2 * NG


def params(b: Ball, way: float = WAY) -> tuple[np.ndarray, np.ndarray]:
    c = constants(b)
    el = c[EL - FS : EL - FS + 2 * NG].copy()
    el[1::2] *= 1e3  # mm
    n, length = (int(c[rolling.STEEPS - FS]), c[rolling.STEEPS + 1 - FS] * 1e3) if hasattr(rolling, "STEEPS") else (0, 0.0)
    rest = c[RELIEF-FS:]
    heavy=np.zeros(3)
    if c[rolling.HEAVY-FS]:
        heavy,rest=rest[-3:],rest[:-3]
    cut = len(rest) - 4 * n
    w = rest[:cut].reshape(-1, ROW)
    waves = np.zeros((len(w) + n, 6))  # a wave: k (1/mm), phase, height (mm), 0; a steep place: its middle (mm), its slope / length, 0, its length (mm)
    waves[: len(w), :5] = w * [1e-3, 1e-3, 1e-3, 1.0, 1e3]
    if n:
        waves[len(w) :, :4] = rest[cut:].reshape(-1, 4) * [1e3, 1e3, 1e3, 1.0 / length]
        waves[len(w) :, 5] = length
    return np.array([b.k, b.radius * 1e3, c[0], c[1], 1.0, way * 1e3, *el, *heavy]), waves  # (once=1: aged is min(1, lain/ONCE_S), as plant/rolling.py now has it)


def start(x, y, seed: int) -> np.ndarray:
    s = np.zeros(NS)
    s[0], s[1] = x, y
    q = np.random.default_rng([seed, 7]).normal(size=(3, 3))
    u, _ = np.linalg.qr(q)
    if np.linalg.det(u) < 0:
        u[:, 0] = -u[:, 0]
    s[4:13] = u.ravel()
    s[13] = 1.0
    s[14:16] = x, y
    s[16] = LAID
    s[17:] = np.tile([x, y], NG)
    return s


@numba.njit(cache=True)
def _slope(waves, p0, p1, p2):
    g0 = g1 = g2 = 0.0
    for i in range(len(waves)):
        if waves[i, 5] > 0:
            d0, d1, d2 = p0 - waves[i, 0], p1 - waves[i, 1], p2 - waves[i, 2]
            c = -waves[i, 3] * math.exp(0.5 - 0.5 * (d0 * d0 + d1 * d1 + d2 * d2) / waves[i, 5] ** 2)
            g0, g1, g2 = g0 + c * d0, g1 + c * d1, g2 + c * d2
        else:
            c = waves[i, 4] * math.sin(waves[i, 0] * p0 + waves[i, 1] * p1 + waves[i, 2] * p2 + waves[i, 3])
            g0, g1, g2 = g0 + c * waves[i, 0], g1 + c * waves[i, 1], g2 + c * waves[i, 2]
    return g0, g1, g2


@numba.njit(cache=True)
def step(s, P, waves, n0, n1, nn0, nn1, dt, m):
    """m substeps of dt s under the slope (n0, n1) (the plate's normal's tangential part: + pulls to +x, +y), whose second derivative is (nn0, nn1) 1/s²·mm."""
    k, r, fs, fk, once, way = P[0], P[1], P[2], P[3], P[4], P[5]
    gk = G / (1.0 + k)
    for _ in range(m):
        x, y, vx, vy = s[0], s[1], s[2], s[3]
        speed = math.sqrt(vx * vx + vy * vy)
        ax, ay = gk * n0 + nn0, gk * n1 + nn1
        given = 0.0
        for i in range(NG):
            f, L = P[6 + 2 * i], P[7 + 2 * i]
            if f == 0.0:
                continue
            given += f
            ex, ey = x - s[17 + 2 * i], y - s[18 + 2 * i]
            e = math.sqrt(ex * ex + ey * ey)
            if e > L:
                ex, ey = ex * L / e, ey * L / e
                s[17 + 2 * i], s[18 + 2 * i] = x - ex, y - ey
            ax, ay = ax - gk * f / L * ex, ay - gk * f / L * ey
        kin = gk * (fk - given)
        lain = s[16] + dt
        aged = min(1.0, math.log10(1.0 + lain / AGE_S) / AGE_DECADES)
        aged += once * (min(1.0, lain / ONCE_S) - aged)
        lim = kin + gk * (fs - fk) * aged
        ex, ey = x - s[14], y - s[15]
        e = math.sqrt(ex * ex + ey * ey)
        if W * W * e > lim:
            q = lim / (W * W * e)
            ex, ey = ex * q, ey * q
            s[14], s[15] = x - ex, y - ey
            s[16] /= 1.0 + e * (1.0 - q) / way
        else:
            s[16] += dt
        hx, hy = -W * W * ex - 2 * W * vx, -W * W * ey - 2 * W * vy
        mag = math.sqrt(hx * hx + hy * hy)
        if mag > lim:
            hx, hy = hx * lim / mag, hy * lim / mag
        ax, ay = ax + hx, ay + hy
        if len(waves) or P[-3] or P[-2] or P[-1]:
            p0, p1, p2 = -r * s[10], -r * s[11], -r * s[12]  # the point it stands on, in its own frame: -r R^T z
            g0, g1, g2 = _slope(waves, p0, p1, p2)
            g0,g1,g2=g0+P[-3],g1+P[-2],g2+P[-1]
            ax += gk * (s[4] * g0 + s[5] * g1 + s[6] * g2)
            ay += gk * (s[7] * g0 + s[8] * g1 + s[9] * g2)
        vx, vy = vx + ax * dt, vy + ay * dt
        s[0], s[1], s[2], s[3] = x + vx * dt, y + vy * dt, vx, vy
        # rolls: ω = z × v / r
        wx, wy = -vy / r * dt, vx / r * dt
        for j in range(3):
            a, b, c = s[4 + j], s[7 + j], s[10 + j]
            a2, b2, c2 = a + wy * c, b - wx * c, c + wx * b - wy * a
            s[4 + j], s[7 + j], s[10 + j] = a2, b2, c2
        if speed > 0:  # keep the rows of unit length and square (first order)
            for j in range(3):
                q = 0.0
                for i in range(3):
                    q += s[4 + 3 * j + i] ** 2
                q = 1.5 - 0.5 * q
                for i in range(3):
                    s[4 + 3 * j + i] *= q


# #2020. Quick ball (556f1e800), timing experiment (33848d495). All laws, limits and marks from this checkout.
import sys,json,os,time
from collections import deque
from functools import cache
from multiprocessing import get_context
from control import balltests
from control.balancer import Balancer
from control.estimator import BallKF
from control.loopmargin import loop_margin
from evals import machines
from host.base.balljudge import judge
from host.base.tracking import rail_score
from host.session.ballplay import Play,check
from host.session.heard import STREAM_OMEGA
from host.session.scriptrun import POSE_TTL_S
from host.base.rate import HOST_HZ
from host.machine.balllag import ball_lag
from host.safety.accel import A_PLAN,V_BALANCE
from hw.ball import BALLS,BENCH
from hw.ballsample import resolve
from hw.camera import Camera
from hw.beat import Beat
from hw.params import drive
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant
HZ=int(HOST_HZ)
dt=1/HZ
ttl=round(POSE_TTL_S*HZ)
B=BALLS[BENCH]
SUB=3
@cache
def build():
    p=Plant(B)
    law=Balancer(B.k,pivot(p),p.tilt_cap,lag=ball_lag(BENCH))
    law.bound(CrankIK(p.rig),p.home,A_PLAN,V_BALANCE)
    cam=Camera(p.rig)
    c0=cam.center+np.array(p.home[:3])+np.array([0,0,cam.plate_top+B.radius_mm])
    px=math.dist(cam.project(c0+np.array([10.,0,0]),np.eye(3)),cam.project(c0,np.eye(3)))/10
    return p,law,px

# Linearized F5, springs between the foot and the plate, both axes about home. No assumed ball changes in the law.
def machine(m,b):
    p,law,px=build()
    g=p.give
    q=m.build
    servo=p.servo_p
    j0=p.j0*q.j0
    d=drive(p.rig,j0)
    kv=servo['kv']*q.kv*j0*d['efficiency']*d['ratio']**2/d['inertia']
    body=p.m.body('plate')
    z=body.ipos[2]
    inertia=sorted(body.inertia)[0]
    roll=(p.plate_top+b.radius_mm*(1+b.k))*1e-3-z
    spec=np.array([servo['kp']*q.kp,kv,g.side*q.side,g.side_c*q.ring,g.tilt*q.tilt,g.tilt_c*q.ring,float(np.ravel(body.mass)[0]),inertia,z-g.centre,law.c[2]*1e-3-g.centre,roll,(1+B.k)/G])
    return spec,(law.lag-1/servo['kp']+servo['td']*(q.td-1))*HZ

@numba.njit(cache=True)
def dynamics(st,x,P,s,waves,m,lean):
    kp,kv,kx,cx,kt,ct,mass,I,mount,piv,roll,scale=m
    h=dt/SUB
    for _ in range(SUB):
        for j in range(2):
            u,v,y,w,r,a=st[j,:6]
            v+=kv*(kp*(x[j]*scale-u)-v)*h
            u+=v*h
            f=-kx*(y-mount*r+piv*u)-cx*(w-mount*a+piv*v)
            ang=(kt*(u-r)+ct*(v-a)-mount*f)/I
            lat=f/mass
            st[j,6]=-1000*(lat+roll*ang)/(1+P[0])
            w+=lat*h
            a+=ang*h
            st[j,0]=u
            st[j,1]=v
            st[j,2]=y+w*h
            st[j,3]=w
            st[j,4]=r+a*h
            st[j,5]=a
        step(s,P,waves,st[0,4]+lean[0],st[1,4]+lean[1],st[0,6],st[1,6],h,1)

def clip2(v,cap):
    n=math.hypot(*v)
    return v if n<=cap else v*(cap/n)

def fly(job):
    name,test,seed,case=job
    p,template,pxmm=build()
    law=Balancer(B.k,template.c,template.cone,lag=template.lag)
    lim=template.limits
    law.shape(lim.omega,lim.w_cap)
    law.limits=lim
    margin=loop_margin(law.K,law.omega,law.calm,law.lag)
    m=machines.learned(name,seed)
    b=resolve(m.ball)
    P,waves=params(b)
    dyn,delay=machine(m,b)
    st=np.zeros((2,7))
    lean=np.sin(np.radians([m.level[1],-m.level[0]]))
    s=start(0.,0.,seed)
    cam=m.camera
    est=BallKF(B.k)
    prog=balltests.program(test,seed)
    check(prog,law)
    pushed=[]
    play=Play(prog,law,lambda t:None,lambda x,y:None,lambda t,v:pushed.append((t,*v)))
    rng=np.random.default_rng([seed,5])
    jitter=np.random.default_rng([seed,11])
    next_f=rng.uniform(0,1/cam.fps)
    beat=Beat(cam.fps)
    received=deque()
    seen=[]
    orders=deque()
    x1=x2=expected=target=np.zeros(2)
    wire=deque([np.zeros(2)]*(math.floor(delay)+1))
    frac=delay%1
    got=0
    exposure=0.
    next_act=0
    n=int(case[1:] or 0)
    kind=case[0]
    ticks=round(n*HZ/1000)
    lo=8*HZ
    hi=13*HZ
    if kind=='J':
        hi=lo+int(jitter.integers(HZ,5*HZ+1))
    if kind=='S':
        lo=int(jitter.integers(4*HZ,18*HZ))
        ticks=round(HZ*.4) if seed%2==0 else int(jitter.integers(1,round(HZ*.4)+1))
        hi=lo+ticks
    next_j=-100*HZ
    frames=deque()
    rows=[]
    ages=[]
    telemetry=[]
    from host.served.cmdage import CommandAge
    from host.rtclient.protocol import TapeSample
    from host.session.modes import Balance
    from tests.test_command_age import DRIVEN
    mode=Balance(law,B.k,B.radius_mm,camera=None,log=False)
    guard=CommandAge()
    pending=[]
    stop=None
    due=None
    braked=0
    i=0
    begin=None
    end=int(HZ*balltests.START_S)
    while i<end:
        while orders and orders[0][0]<=i:
            _,target,exposure=orders.popleft()
            got=i
        age=i-got
        cap=lim.rate_at(math.hypot(*x2),dt)*dt
        if age<=ttl:
            x1=x1+STREAM_OMEGA*dt*(target-x1)
            step_x=STREAM_OMEGA*dt*(x1-x2)
            new=x2+clip2(step_x,cap)
            if math.hypot(*step_x)>cap:
                x1=new+clip2(x1-new,cap/(STREAM_OMEGA*dt))
        else:
            braked+=1
            new=x2+math.exp(-STREAM_OMEGA*dt)*clip2(STREAM_OMEGA*dt*(x1-x2),cap)
            x1=new+math.exp(-STREAM_OMEGA*dt)*(x1-x2)
        x2=new
        if begin is not None:
            rel=i-begin
            total=1e3*(i*dt-exposure)
            if lo<=rel<hi: ages.append(total)
            if stop is None:
                if i%16==seed%16:
                    guard.ticks(pending)
                    pending.clear()
                    guard.judge(mode,DRIVEN._replace(link_s=i*dt,aim_age_ms=total))
                    if guard.take(mode) is not None: stop=rel*dt
                else:
                    pending.append(TapeSample(i*dt,(),(),0,0,0,(),i*dt,(),total))
            if rel%4==0: rows.append((rel*dt,s[0],s[1],*x2))
        wire.append(x2)
        last=wire.popleft()
        u=(1-frac)*wire[0]+frac*last
        dynamics(st,u,P,s,waves,dyn,lean)
        i+=1
        t=i*dt
        if t>=next_f:
            ready=math.ceil((next_f+cam.latency-cam.wire/2)/cam.wire)*cam.wire
            stamp=beat(ready)-cam.latency
            obs=s[:2]+rng.normal(0,cam.noise_px/pxmm,2)
            frames.append((ready,stamp,obs))
            seen.append((stamp,*obs))
            next_f+=1/cam.fps
        if math.hypot(s[0],s[1])>128 and begin is not None:
            rows.append(((i-begin)*dt,s[0],s[1],*x2))
            break
        rel=-1 if begin is None else i-begin
        if i>=next_act:
            late=lo<=rel<hi
            gap=ticks if kind in ('T','S') and late else 1
            next_act=i+gap
            lag=ticks if kind=='D' and late else 0
            if kind=='J':
                if i>=next_j or rel==lo or rel==hi:
                    ms=jitter.uniform(40,120) if late else jitter.uniform(5,15)
                    jp=round(ms*HZ/1000)
                    next_j=i+int(jitter.integers(40,161))
                lag=jp
            while frames and frames[0][0]<=t+1e-12:
                _,ts,xy=frames.popleft()
                if ts>est.t: est.predict(ts,x2)
                est.correct(ts,xy)
            est.predict(t,expected)
            expected=expected+(x2-expected)*(1-math.exp(-gap_before/law.lag)) if i>1 else x2
            gap_before=gap*dt
            state=est.state()
            play.tick(t,state)
            if play.t0 is not None and begin is None:
                begin=i
                end=i+round(prog.secs*HZ)
            law(t,state)
            orders.append((i+lag,law.a,est.seen if state['ok'] else t))
    assert begin is not None,(case,name,test,seed,'no start')
    rows=np.array(rows)
    seen=np.array(seen)
    seen[:,0]-=play.t0
    r=rail_score(rows[:,0],rows[:,1:3])
    tilt=np.degrees(rows[:,3:5]*(1+B.k)/G)
    v=judge(prog,seen,prog.secs,started=True,pushed=[(a-play.t0,x,y) for a,x,y in pushed],tilt=np.column_stack((rows[:,0],tilt)))
    rail=r["first_s"] if r["contacts"] else v["rail"]["first_s"]
    settles=[(a["at_s"],a["back_s"]) for a in v.get('pushes',[])] if prog.pushes else [(a["t_s"],a["settle_s"]) for a in v["steps"]["each"]]
    return dict(name=name,test=test,seed=seed,case=case,rail=rail,settle=settles,ok=bool(v["ok"] and rail is None),void=v['void'],fail=v.get("fail",{}).get("why"),brake=braked,ms=np.round(np.percentile(ages,[0,5,50,95,100]),2).tolist() if ages else [],lo=lo,hi=hi,margin=margin,stop=stop)
if __name__=='__main__':
    starttime=time.monotonic()
    out=os.environ['OUT']
    cases=sys.argv[1].split(',')
    jobs=[(name,test,seed,case) for seed in range(int(sys.argv[2]),int(sys.argv[3])) for name in ('tennis','pingpong') for test in ('G1','H1') for case in cases]
    if cases==["lost"]: jobs=[('pingpong', 'G1', 4, 'T40'), ('tennis', 'G1', 6, 'T40'), ('tennis', 'G1', 10, 'T40'), ('pingpong', 'G1', 10, 'T40'), ('pingpong', 'H1', 10, 'T40'), ('pingpong', 'H1', 19, 'T40'), ('pingpong', 'H1', 4, 'T50'), ('tennis', 'G1', 10, 'T60'), ('tennis', 'H1', 10, 'T60'), ('pingpong', 'G1', 11, 'T50'), ('pingpong', 'G1', 11, 'T60'), ('tennis', 'H1', 14, 'T60'), ('pingpong', 'G1', 19, 'T60'), ('pingpong', 'H1', 19, 'T60'), ('tennis', 'G1', 0, 'T100'), ('tennis', 'H1', 3, 'T80'), ('tennis', 'G1', 4, 'T80'), ('pingpong', 'H1', 4, 'T80'), ('tennis', 'G1', 10, 'T80'), ('tennis', 'H1', 10, 'T80'), ('pingpong', 'G1', 10, 'T80'), ('tennis', 'G1', 11, 'T80'), ('pingpong', 'G1', 11, 'T80'), ('pingpong', 'H1', 11, 'T80'), ('tennis', 'G1', 12, 'T100'), ('tennis', 'G1', 12, 'T80'), ('tennis', 'H1', 13, 'T80'), ('tennis', 'H1', 14, 'T80'), ('pingpong', 'G1', 17, 'T80'), ('pingpong', 'G1', 19, 'T80'), ('pingpong', 'H1', 19, 'T80'), ('tennis', 'G1', 21, 'T80'), ('tennis', 'G1', 22, 'T80'), ('tennis', 'G1', 0, 'D100'), ('tennis', 'G1', 0, 'D110'), ('pingpong', 'G1', 0, 'D110'), ('pingpong', 'G1', 5, 'T110'), ('tennis', 'G1', 10, 'T110'), ('pingpong', 'G1', 10, 'T110'), ('tennis', 'G1', 12, 'T110'), ('pingpong', 'G1', 19, 'T110'), ('pingpong', 'H1', 19, 'T110')]
    with get_context("spawn").Pool(4) as pool,open(out+'/rows.jsonl','w') as f:
        for i,v in enumerate(pool.imap_unordered(fly,jobs)):
            print(json.dumps(v,default=float),file=f,flush=True)
            if i==0: print("margin",v['margin'])
            if len(jobs)<=20 or i%20==0:print(i,v['name'],v['test'],v['seed'],v['case'],v['rail'],v['ok'],v['void'],v['fail'],v['ms'],round(time.monotonic()-starttime,2),flush=True)
    print('done',len(jobs),time.monotonic()-starttime)
