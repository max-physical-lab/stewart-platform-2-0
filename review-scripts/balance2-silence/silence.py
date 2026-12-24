"""One hub on the emulated machine; a ball test, and in its middle one thing falls silent for each of the times given; what followed, a line each.
argv: test(G2|F3|H3) kind(stall|sends|daemon|camera|lease|twin) cone|nocone seed dt..."""
import asyncio, json, math, os, signal, sys, threading, time, tempfile
sys.path.insert(0, os.getcwd())
os.environ["SP2_STATE_DIR"] = tempfile.mkdtemp(prefix="sil"); os.environ.setdefault("SP2_NO_JOBDESK","cloud session")
import numpy as np
from tests import built; built.ball_lag_path()
from control import balltests
from host.session.host import Hold
from host.session.modes import Balance
from tests.realws import emu_server, run, until, enable_on
from tests.emufix import sent_with_status, commanded_accel
test, kind, cone, seed, *dts = sys.argv[1:] if len(sys.argv) > 4 else ('F3','x','cone','1'); dts = [float(x) for x in dts]; rng = np.random.default_rng([int(seed), len(test+kind), ord(test[0])])
balltests.SECS = 9.0 if test[0]!="H" else 13.0
from host.session import modes as M
async def main():
    T0=time.time(); L=lambda *a: print(round(time.time()-T0,1),*a,file=sys.stderr,flush=True)
    async with emu_server(booted=True, camera="emu") as (c, hub, live):
        L("up"); live.stage_max = "S2"; ws = await c.ws_connect("/ws"); got = []; pages=[ws]
        async def pump(w):
            while (m := await w.receive()).type.name == "TEXT":
                m = json.loads(m.data)
                if m.get("type") not in ("frame",): got.append(m)
                if m.get("type") == "hello": w._you = m["you"]
        tasks=[asyncio.create_task(pump(ws))]
        await until(lambda: hasattr(ws, "_you"), 60)
        send = lambda **m: pages[-1].send_str(json.dumps(m))
        await send(type="claim"); await until(lambda: hub.lease.holder == ws._you); await enable_on(ws, live, 60)
        await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
        L("on, camera live"); s = live.session; mach = s.machine; client = mach.client
        async def nap(d):
            b, w0 = s.clock.now(), time.time()
            while s.clock.now() - b < d and time.time() - w0 < 30: await asyncio.sleep(.004)
        if cone == "nocone":
            orig = mach.resume_motion; mach.resume_motion = lambda cone=None: orig(None)
        for dt in dts:
            got.clear(); await send(type="sim", action="place", xy=[15, 0]); n0 = len(s.log.events())
            with sent_with_status(s) as rows:
                import types; rows.machine = types.SimpleNamespace(host_time=lambda x: x)
                await send(type="mode", mode="balance", test=test, seed=int(seed), record=f"r{int(dt*1000)}")
                await until(lambda: (tr := live.trials.trial) is not None and tr.start_s is not None, 60)
                L("began"); t0 = live.trials.trial.t0; p = live.trials.trial.test
                at = p.pushes[0][0] + rng.uniform(0, .6) if p.pushes else rng.uniform(.6, 6)
                await until(lambda: s.clock.now() >= t0 + at, 60); began = s.clock.now(); wall0 = time.time(); mode0 = s.host.mode
                scale = 1.0
                if kind == "stall":
                    def hold():
                        with s.runner.lock:
                            b, w0 = s.clock.now(), time.time()
                            while s.clock.now() - b < dt and time.time() - w0 < 30: time.sleep(.004)
                    th = threading.Thread(target=hold); th.start(); await asyncio.to_thread(th.join)
                elif kind == "sends":
                    real = client.send_pose_target; client.send_pose_target = lambda *a: None
                    await nap(dt); client.send_pose_target = real
                elif kind == "daemon":
                    pid = client_pid(mach); os.kill(pid, signal.SIGSTOP); await nap(dt); os.kill(pid, signal.SIGCONT)
                elif kind == "camera":
                    cam = s.runner.sensor.sensor; real = cam.update; cam.update = lambda: (real(), [])[1]
                    await nap(dt); cam.update = real
                elif kind in ("lease", "twin"):   # the page leaves and another leads dt later; twin: with the sends silent meanwhile
                    real = client.send_pose_target
                    if kind == "twin": client.send_pose_target = lambda *a: None
                    w = await c.ws_connect("/ws"); tasks.append(asyncio.create_task(pump(w))); await until(lambda: hasattr(w, "_you"))
                    await pages[-1].close(); pages.append(w); await nap(dt); client.send_pose_target = real
                    await send(type="claim")
                L("silence over"); wall = time.time() - wall0; silent = s.clock.now() - began
                await until(lambda: any(m["type"] == "trial" for m in got), 90)
                tr = next(m for m in got if m["type"] == "trial")
                await until(lambda: isinstance(s.host.mode, Hold), 20); await asyncio.sleep(.7)
                a = np.array(s.host.setpoint); await asyncio.sleep(.5); still = float(np.abs(np.array(s.host.setpoint) - a).max())
            on = [(t, r[0]) for t, r in zip(rows.times, rows) if r[2] == "on"]; tt = np.array([x[0] for x in on]); qq = np.array([x[1] for x in on])
            keep = np.r_[True, np.diff(np.maximum.accumulate(tt)) > 0]; tt, qq = tt[keep], qq[keep]
            from host.safety.accel import guard_readings
            _, A = guard_readings(tt, qq); acc = list(A.max(1)); j = int(np.argmax(acc)); ctx = [round(float(tt[j + 1] + mach._link_off - began), 3), [round(1e3 * float(x), 2) for x in np.diff(tt[max(0, j - 1):j + 5])]]
            maxdt = round(1e3 * float(np.diff(tt).max()), 1); np.savez(f"{os.environ['SP2_STATE_DIR']}/{test}-{kind}-{dt}.npz", t=tt + mach._link_off - began, q=qq)
            ev = [e for e in s.log.events()[n0:]] if isinstance(s.log.events(), list) else []
            names = {}
            for e in ev:
                w = e["kind"]; names[w] = names.get(w, 0) + 1
            whys = [str(e.get("why"))[:140] for e in ev if e["kind"] in ("rt_trip", "trip", "rt_abandon", "rt_abandoned", "motion_refused", "motion_unanswered", "watchdog_hold")]
            ball = s.emulator.world["ball"]; st = s.status()
            v = tr.get("test") or {}
            print(json.dumps(dict(test=test, kind=kind, cone=cone, dt=dt, at=round(at, 2), silent=round(silent, 3), wall=round(wall, 2), ended=str(tr.get("ended"))[:160], said=str(v.get("said"))[:170], ok=v.get("ok"), void=str(v.get("void"))[:100], state=st.state, fault=st.fault, trips=s.runner.trips, tripped=s.runner.tripped, still=round(still, 4), tilt=round(float(np.hypot(*(a[3:5]))), 2), peak=round(max(acc)), ctx=ctx, maxdt=maxdt, ball="off the plate" if ball is None else [round(math.hypot(*ball["pos"][:2])), round(math.hypot(*ball["vel"][:2]))], ev={k: n for k, n in names.items() if k not in ("frame",)}, whys=whys, rows=[{k: (str(v)[:120]) for k, v in e.items() if k not in ('t','wall','seq')} for e in ev if e['kind'] in ('lost','stop','process_stall','motion_abandoned','rt_stream_expired','rt_tube_exit','host_quiet','rt_link_state')], quiet=None if mach.motion_hold() is None else mach.motion_hold())), flush=True)
            # and without a person: the next balance only needs its request
            if s.status().state != "on": print(json.dumps(dict(NOT_ON=s.status().state, fault=s.status().fault))); await enable_on(pages[-1], live, 60)
            if hub.lease.holder != pages[-1]._you: await send(type="claim"); await until(lambda: hub.lease.holder == pages[-1]._you, 30)
            got.clear(); await send(type="sim", action="place", xy=[15, 0]); await send(type="mode", mode="balance", secs=1.5)
            await until(lambda: any(m["type"] == "trial" for m in got) or any(m["type"] in ("error", "refused") for m in got), 60)
            nxt = [m.get("ended") or m.get("message") for m in got if m["type"] in ("trial", "error", "refused")]
            if nxt != ["done"]: print(json.dumps(dict(NEXT=nxt)), flush=True)
            await until(lambda: isinstance(s.host.mode, Hold), 20); await asyncio.sleep(.3)
        for t in tasks: t.cancel()
def client_pid(m):
    import subprocess
    for o in [m, *vars(m).values()]:
        p = getattr(o, "proc", None)
        if isinstance(p, subprocess.Popen): return p.pid
        for q in vars(o).values() if hasattr(o, "__dict__") else ():
            if isinstance(getattr(q, "proc", None), subprocess.Popen): return q.proc.pid
    raise SystemExit("no daemon pid")
if __name__ == '__main__':
    try: run(main(), 900)
    finally:
        import subprocess as sp
        sp.run(["pkill","-P",str(os.getpid())])
