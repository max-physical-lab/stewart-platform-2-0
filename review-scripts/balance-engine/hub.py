import sys,json; S,test,seed,scale=sys.argv[1:5]; sys.path.insert(0,"/home/user/stewart-platform-2-0")
from evals.servedbalance import free_port,told,PARK_POSE,Hub,build_daemon,tape_file,RunLog,loop_health
from host.tapes import tape
import numpy as np
with Hub(free_port(),float(scale),("--truth-ball","tennis")) as hub:
    told(hub,"power","enable"); told(hub,"move","--target",",".join(f"{v:g}" for v in PARK_POSE)); told(hub,"sim","place","xy=5,-8")
    out=[]
    for rep in range(2):
        said=hub.cli("mode","balance","--test",test,"--seed",str(int(seed)+rep),"--record",f"e-{test}-{seed}-{rep}",timeout=500)
        f=tape_file(f"e-{test}-{seed}-{rep}",hub.state_dir/"tapes"); run,doc=RunLog.read_tape(f)
        ev=[(e["what"],e.get("fields")) for e in doc.events if e.get("type")=="log" and e["what"].startswith("rt_")]
        q=np.asarray(run.q_cmd if hasattr(run,"q_cmd") else run.cmd_q if hasattr(run,"cmd_q") else 0)
        from host.safety.accel import guard_readings
        age=[getattr(run,n) for n in ("aim_age_ms","aim_age") if hasattr(run,n)]
        a=np.asarray(age[0],float) if age else np.array([np.nan]); a=a[np.isfinite(a)]
        loop=loop_health((doc.end or {}).get("loop"),"emu").get("loop") or {}
        v=(said.get("result") or {}).get("trial",{}).get("test")
        print(json.dumps(dict(test=test,seed=int(seed)+rep,ok=said.get("ok"),err=said.get("error"),events=ev[:12],age_ms=[round(float(np.percentile(a,p)),1) for p in (50,99,100)] if len(a) else None,neg=int((a<0).sum()),loop={k:loop.get(k) for k in ("ticks","overruns","max_ms","valid")},verdict={k:v[k] for k in ("ok","void","fail") if k in v} if v else None,ended=(doc.end or {}).get("ended"),attrs=[n for n in vars(run)][:30] if rep==0 else None),default=str)[:1500],flush=True)
