"""One line a group: python tab.py FILE.jsonl key,key"""
import json,sys,collections; import numpy as np
keys=sys.argv[2].split(','); G=collections.OrderedDict()
for l in open(sys.argv[1]):
    r=json.loads(l); G.setdefault(tuple(json.dumps(r.get(k)) if isinstance(r.get(k),(dict,list)) else str(r.get(k)) for k in keys),{}).setdefault(r['case']+(str(r.get('dv','')) if r['case']=='push' else ''),[]).append(r)
for k,c in G.items():
    o=' '.join(f'{x:10}' for x in k)
    if 'hold' in c: q=c['hold']; o+=f" | hold: large {100*np.mean([r['large'] for r in q]):3.0f} % of s, usual {np.median([r['usual'] for r in q]):.2f} worst {max(r['most'] for r in q):.2f} deg, ball {np.median([r['ball'] for r in q]):.1f} mm"
    if 'sway' in c: q=c['sway']; o+=f" | sway {np.median([r['start'] for r in q]):.1f} deg, rate {np.median([r['rate'] for r in q]):+.2f} worst {max(r['rate'] for r in q):+.2f} /s"
    for p in [x for x in c if x.startswith('push')]: q=c[p]; b=[r['back'] for r in q]; o+=f" | {p}: rail {sum(r['rail'] for r in q)}/{len(q)} far p50 {np.median([r['far'] for r in q]):.0f} max {max(r['far'] for r in q):.0f} back {np.median([9 if x is None else x for x in b]):.2f} s"
    if 'steps' in c: q=c['steps']; e=sum([r['ends'] for r in q],[]); st=sum([r['settles'] for r in q],[]); o+=f" | steps: end p50 {np.median(e):.1f} p90 {np.percentile(e,90):.1f} mm, not in 10 mm {sum(x is None for x in st)}/{len(st)}, there p50 {np.median([9 if x is None else x for x in st]):.2f} s, far {max(r['far'] for r in q):.0f}"
    if 'lean' in c: q=c['lean']; o+=f" | lean: far {max(r['far'] for r in q):.0f}, back {np.median([9 if r['back'] is None else r['back'] for r in q]):.2f} s, end {np.median([r['end'] for r in q]):.1f}"
    if 'path' in c: q=c['path']; o+=f" | path rms {np.median([r['rms'] for r in q]):.1f} most {max(r['most'] for r in q):.1f}"
    print(o)
