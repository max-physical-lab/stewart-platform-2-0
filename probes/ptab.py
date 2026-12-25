import json,sys,collections
import statistics as st
o=collections.OrderedDict()
for f in sys.argv[1:]:
    for l in open(f):
        d=json.loads(l); o.setdefault((f.split("/")[-1][:-6],d["truth"],d["case"].split("=")[-1]),[]).append(d)
for k,v in o.items():
    past=sorted(x["past"] for x in v)
    print(f"{k[0]:12} {k[1]:7} held {k[2]:>4} n{len(v):3} rail {sum(x['hits']>0 for x in v):2} past p50 {st.median(past):4.0f} max {past[-1]:4.0f} | not back in 7 s {sum(x['back'] is None for x in v)} back p50 {st.median([x['back'] for x in v if x['back'] is not None]):.1f} | tilt at let-go {st.median([x['tilt0'] for x in v]):4.1f}/{max(x['tilt0'] for x in v):4.1f} | drag {st.median([x['drag0'] for x in v]):4.0f} max {max(x['drag0'] for x in v):4.0f}")
