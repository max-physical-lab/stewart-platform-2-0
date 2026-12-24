import json, sys
from collections import defaultdict
rows = [json.loads(x) for f in sys.argv[1:] for x in open(f)]
key = lambda r: (r["ball"], r["ticks"], r["space"], r["trim"], r["law"])
g = defaultdict(list)
for r in rows: g[key(r)].append(r)
print(len(rows), "runs; trips:", sum(bool(r["trip"]) for r in rows))
print("ball ticks space trim law | n trips | a a+2ramps >3000% >4000% | stride +ramps v | limited% tail short unver exits | deg off the unlimited tracker, s so, crank deg | lag / tracker's ms rms/ideal | belt p99.9, over 5 ms p99.9, 10 ms | err rpm gyro")
for k in sorted(g):
    v = g[k]
    m = lambda f: max(r[f] for r in v)
    w = lambda f: sum(r[f] * r["ticksn"] for r in v) / sum(r["ticksn"] for r in v)
    s = lambda f: sum(r[f] for r in v)
    print(*k, "|", len(v), sum(bool(r["trip"]) for r in v), "|", f"{m('a'):.0f} {m('a2'):.0f} {100*w('over3'):.1f} {100*w('over4'):.1f} | {m('stride'):.3f} {m('stride2'):.3f} {m('v'):.1f} | {100*s('limited')/s('ticksn'):.1f} {s('tail')} {s('short')} {s('unver')} {s('exits')} | {m('behind_ideal'):.2f} {s('clip_s')/s('secs')*100:.1f}% {m('behind_q'):.2f} | {1e3*m('lag'):.0f}/{1e3*m('lag_ideal'):.0f} mean {1e3*w('lag'):.1f}/{1e3*w('lag_ideal'):.1f} {w('rms'):.2f}/{w('rms_ideal'):.2f} | {m('belt'):.0f} {m('belt999'):.0f}, {m('belt5'):.0f} {m('belt5_999'):.0f}, {m('belt10'):.0f} | {m('err'):.1f} {m('rpm'):.0f} {m('gyro'):.2f}")
