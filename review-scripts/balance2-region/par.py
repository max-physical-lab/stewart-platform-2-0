"""Every test binary of `cargo test --release` in rtcore dir, four at a time. python par.py RTCORE_DIR packages..."""
import json,os,re,subprocess,sys
from concurrent.futures import ThreadPoolExecutor
d=sys.argv[1]; pk=[x for p in sys.argv[2:] for x in ("-p",p)]
env={**os.environ,"CARGO_PROFILE_RELEASE_DEBUG_ASSERTIONS":"true"}
o=subprocess.run(["cargo","test","--release","--no-run","--message-format=json",*pk],cwd=d,env=env,capture_output=True,text=True)
if o.returncode: print("BUILD",o.stderr[-1500:]); sys.exit(2)
bins=[(os.path.dirname(m["manifest_path"]),m["executable"]) for m in map(json.loads,o.stdout.splitlines()) if m.get("executable") and m["profile"]["test"]]
def go(b):
    r=subprocess.run([b[1]],cwd=b[0],env={**env,"CARGO_MANIFEST_DIR":b[0]},capture_output=True,text=True); return os.path.basename(b[1]),r.returncode,r.stdout+r.stderr
with ThreadPoolExecutor(4) as p: res=list(p.map(go,bins))
n=sum(int(x) for _,_,t in res for x in re.findall(r"(\d+) passed",t)); bad=[(b,sorted(set(re.findall(r"^test (\S+).*FAILED",t,re.M))) or t[-300:]) for b,c,t in res if c]
print(len(res),"binaries",n,"passed; red:",bad or "none")
