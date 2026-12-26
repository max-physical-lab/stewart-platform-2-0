import sys, pathlib, json,os
from source.cloudplan import Part
from source.cloudwork import Bench, Share
from source.cloudverdict import is_red
out=pathlib.Path(os.environ['OUT'])
parts=[Part.of(d) for d in json.loads((out/'parts.json').read_text())]
pending=[Share('age',[part]) for part in reversed(parts)]
results=[]
def saved(group):
    results.extend(group.records)
    (out/'results.json').write_text(json.dumps(results))
    for r in group.records:
        if is_red(r):print('failure',r['file'],r.get('red'),r.get('tail',''),flush=True)
Bench(4,'203e027c5',lambda:pending.pop() if pending else None,saved).work()
assert len(results)==len(parts)
bad=[r for r in results if is_red(r)]
for r in bad: print(r['file'],r['rc'],r.get('red'),r.get('tail',''))
print('parts',len(results),'passed',sum(len(r.get('tests',{})) for r in results),'skipped',sum(len(r.get('skipped',[])) for r in results),'red',len(bad),'red_once',[r['file'] for r in results if 'red_once' in r])
sys.exit(int(bool(bad)))
