"""Throw-away: leave out the planted faults that do not compile. Run from the repo root: python rsfix.py OUTDIR [DROP.json] ; writes OUTDIR/drop.json."""
import json, os, pathlib, subprocess, sys, time
OUT = pathlib.Path(sys.argv[1]); H = pathlib.Path(__file__).resolve().parent
drop = set(json.load(open(sys.argv[2]))) if len(sys.argv) > 2 else set()
end = time.time() + float(os.environ.get('BUDGET', 240))
def sh(*a, **k): return subprocess.run(a, capture_output=True, text=True, **k)
def plant():
    sh('git', 'checkout', '-q', '--', 'rtcore'); json.dump(sorted(drop), open(OUT / 'drop.json', 'w'))
    r = sh(sys.executable, str(H / 'rsmut.py'), '.', str(OUT / 'table.jsonl'), str(OUT / 'drop.json')); print(r.stdout.strip()[-200:], r.stderr.strip()[-800:]); return json.load(open(OUT / 'table.jsonl.regions'))
odd = []
for turn in range(60):
    reg = plant(); t0 = time.time(); bad = set(); seen = 0; left = []
    r = sh('cargo', 'check', '--locked', '--manifest-path', 'rtcore/Cargo.toml', '--workspace', '--message-format=json')
    for line in r.stdout.splitlines():
        m = json.loads(line)
        if m.get('reason') != 'compiler-message' or m['message']['level'] != 'error': continue
        m = m['message']; seen += 1
        def spans(m): return m['spans'] + [s for c in m.get('children', []) for s in c['spans']]
        got = None
        for s in sorted(spans(m), key=lambda s: not s['is_primary']):
            q = 'rtcore/' + s['file_name']
            hit = [(e - a, i) for a, e, i in reg.get(q, []) if a <= s['byte_start'] and s['byte_end'] <= e]
            if hit: w = min(hit)[0]; got = {i for k, i in hit if k == w}; break
        if got: bad |= got
        elif m['spans']: left.append(((m.get('code') or {}).get('code'), m['spans'][0]['file_name'], m['spans'][0]['line_start'], m['message'][:200]))
    if not bad and left:   # an error outside every fault: the faults of its line go
        for c, f, l, msg in left:
            src = pathlib.Path('rtcore/' + f).read_bytes(); st = sum(len(x) + 1 for x in src.split(b'\n')[:l - 1]); en = st + len(src.split(b'\n')[l - 1])
            bad |= {i for a, e, i in reg.get('rtcore/' + f, []) if a < en and e > st}
        odd += left
    print(f'turn {turn}: rc {r.returncode} errors {seen} out {len(bad)} outside {len(left)} {time.time() - t0:.1f} s', left[:2] if not bad else '', flush=True)
    if r.returncode == 0: break
    if not bad: print(r.stderr[-3000:]); break
    drop |= bad
    if time.time() > end: print('out of time'); break
json.dump(sorted(drop), open(OUT / 'drop.json', 'w')); json.dump(odd, open(OUT / 'odd.json', 'w'))
print('left out', len(drop)); sys.exit(r.returncode)
