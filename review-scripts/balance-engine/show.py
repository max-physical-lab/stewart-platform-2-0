import json,sys,collections
import numpy as np
rows=[json.loads(l) for l in open(sys.argv[1])]
g=collections.defaultdict(list)
for r in rows: g[(r["set"],r["engine"])].append(r)
print(len(rows),"rows")
print(f"{'set':8}{'eng':5}{'n':>4}{'trip':>5}{'err':>4}{'short':>6}{'unver':>6}{'bout':>6}{'exits':>6}{'refus':>6}{'aged':>5}{'neg':>4}{'rail':>5}{'read':>6}{'speed':>6}{'stride':>7}{'age ms':>8}{'offF':>6}{'endr90':>7}")
for k in sorted(g):
    v=[r for r in g[k] if "read" in r]; e=[r for r in g[k] if "read" not in r]
    if not v: print(k,"all errors",e[0]["ended"][:200]); continue
    s=lambda n: int(sum(r[n] for r in v)); m=lambda n: max(r[n] for r in v)
    print(f"{k[0]:8}{k[1]:5}{len(v):4}{s('trips'):5}{len(e):4}{s('short'):6}{s('unver'):6}{s('budget_out'):6}{s('exits'):6}{s('refused'):6}{sum(bool(r['aged']) for r in v):5}{sum(r.get('neg',0) for r in v):4}{sum(r['rail']>0 for r in v):5}{m('read'):6.0f}{m('speed'):6.1f}{m('stride'):7.3f}{1e3*m('age'):8.1f}{m('off'):6.1f}{np.percentile([r['end_r'] for r in v if r['ended']=='done'] or [0],90):7.1f}")
for r in rows:
    if r["ended"] not in ("done","stop") or r.get("aged") or r.get("held") is False: print({k:r.get(k) for k in ("set","engine","test","seed","spacing","host","ended","aged","held","stderr")})
