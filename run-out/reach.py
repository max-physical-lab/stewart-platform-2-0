import sys, pathlib, json, os
from source.cloudplan import Part
from source.cloudwork import Bench, Share
from source.cloudverdict import is_red
out=pathlib.Path(os.environ['OUT'])
group=Share('age',[Part.of(d) for d in json.loads((out/'parts.json').read_text())])
pending=[group]
def saved(group):
    (out/'results.json').write_text(json.dumps(group.records))
Bench(4,'203e027c5',lambda:pending.pop() if pending else None,saved).work()
assert len(group.records)==len(group.parts)
bad=[r for r in group.records if is_red(r)]
for r in bad: print(r['file'],r['rc'],r.get('red'),r.get('tail',''))
print('parts',len(group.records),'passed',sum(len(r.get('tests',{})) for r in group.records),'skipped',sum(len(r.get('skipped',[])) for r in group.records),'red',len(bad),'red_once',[r['file'] for r in group.records if 'red_once' in r])
sys.exit(int(bool(bad)))
