"""Throw-away: which G474 unit-test functions go red for which fault. Repo root: python ckill.py OUTDIR DROP K N [regex on `set kind file fn`]; SAN=1: with ASan and UBSan."""
import collections, gzip, json, os, pathlib, random, re, subprocess, sys, time
OUT, DROP, K, N = pathlib.Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4]); PICK = re.compile(sys.argv[5]) if len(sys.argv) > 5 else None
H = pathlib.Path(__file__).resolve().parent; t0 = time.time(); J = int(os.environ.get("J", 4)); end = t0 + float(os.environ.get('BUDGET', 280))
G = pathlib.Path('firmware/g474')
if (r := subprocess.run([sys.executable, str(H / 'cmut.py'), '.', str(OUT / 'ctable.jsonl'), DROP], capture_output=True, text=True)).returncode: sys.exit(r.stderr)
print(r.stdout.strip()); print(subprocess.run([sys.executable, str(H / 'cprep.py')], cwd=G, capture_output=True, text=True, check=True).stdout.strip())
B = G / 'build-trs'; B.mkdir(exist_ok=True)
fl = ['-std=gnu11', '-w', '-ffp-contract=off', '-O1', '-Icore', '-I../common', '-Itest', '-Iinclude'] + (['-fsanitize=address,undefined', '-fno-sanitize-recover=undefined'] if os.environ.get('SAN') else [])
src = [str(p.relative_to(G)) for p in sorted(G.glob('core/*.c')) + sorted(G.glob('test/ut_*.c'))]
ps = []; objs = []
def end_one():
    p, s = ps.pop(0)
    if p.wait(): sys.exit(f'{s}: ' + p.stderr.read().decode()[-1500:])
for s in src:
    o = 'build-trs/' + s.replace('/', '_') + '.o'; objs.append(o)
    ps.append((subprocess.Popen(['cc', *fl, '-c', s, '-o', o], cwd=G, stderr=subprocess.PIPE), s))
    if len(ps) >= J: end_one()
while ps: end_one()
subprocess.run(['cc', *fl, *objs, '-lm', '-o', 'build-trs/fwtest'], cwd=G, check=True); print(f'build {time.time() - t0:.0f} s', flush=True)
exe = str((B / 'fwtest').resolve()); T = B.resolve()
def read(f):
    r = {}; m = 0
    for l in open(f):
        w = l.split()
        if w[0] == 'M': m = int(w[1]); r[m] = {}
        elif w[0] == 'T': r.setdefault(m, {})[w[1]] = (w[2], float(w[3]), int(w[4]))
    return r
rf = T / 'reach'; rf.unlink(missing_ok=True); ta = time.time()
subprocess.run([exe, str(T / 'base')], cwd=G, env={**os.environ, 'TRS_REACH': str(rf)}, stdout=subprocess.DEVNULL, check=True)
base = read(T / 'base')[0]; print(f'whole run {time.time() - ta:.1f} s;', len(base), 'results; red without a fault', [(n, v[0]) for n, v in base.items() if v[0] != '0'], 'slowest', sorted(((v[1], n) for n, v in base.items()), reverse=True)[:12], flush=True)
pid = {v[2]: n for n, v in base.items()}; reach = collections.defaultdict(set)
for l in open(rf):
    p, b = l.split()
    if int(p) in pid and base[pid[int(p)]][0] == '0': reach[int(b)].add(pid[int(p)])
json.dump({n: v[:2] for n, v in base.items()}, open(OUT / 'base.json', 'w'), indent=0)
if K == 0:
    ix = {n: i for i, n in enumerate(sorted(base))}
    with gzip.open(OUT / 'reach.json.gz', 'wt') as f: json.dump({'tests': sorted(base), 'reach': {b: sorted(ix[t] for t in v) for b, v in reach.items()}}, f)
(T / 'limits').write_text(''.join(f' {n} {v[1]:.3f}' for n, v in base.items()) + ' ')
wrap = {}   # the ut_x a test function runs in: ut_x is entered for its functions
txt = {p.name: p.read_text() for p in (G / 'test').glob('ut_*.c')}
for n, s in txt.items():
    for m in re.finditer(r'(?ms)^void (ut_\w+)\(void\) \{((?:[^\n]*(?= \}\n))|(?:\n.*?(?=^\})))', s):
        for x in re.findall(r'TR\("([^"]+)"', m[2]):
            if x[0] != '*': wrap[x] = '*' + m[1]
wrap2 = lambda x: [wrap[x]] + (['*ut_app'] if wrap[x] == '*ut_app_health' else []) if x in wrap else []
rows = [json.loads(l) for l in open(OUT / 'ctable.jsonl')]; rows = [x for x in rows if 'g474' in x['file'] or 'common' in x['file']]
if PICK: rows = [x for x in rows if PICK.search(f"{x['set']} {x['kind']} {x['file']} {x['fn']}")]
random.Random(7).shuffle(rows); at = K * len(rows) // N; rows = (rows[at:] + rows[:at])[:1500]; jobs = [[] for _ in range(J)]; none = 0
for k, x in enumerate(rows):
    ts = reach.get(x['base'], ())
    if ts: jobs[k % J].append(f"{x['id']} " + ' '.join(sorted(set(ts) | {w for t in ts for w in wrap2(t)})) + '\n')
    else: none += 1
print(f'{len(rows)} faults here, {none} passed by no test', flush=True)
for j in range(J): (T / f'jobs{j}').write_text(''.join(jobs[j]))
ps = [subprocess.Popen([exe, str(T / f'res{j}'), str(T / 'limits'), str(T / f'jobs{j}')], cwd=G, env={**os.environ, 'BUDGET': str(max(5, end - time.time()))}, stdout=subprocess.DEVNULL) for j in range(J)]
for p in ps: p.wait()
n = c = 0
with open(OUT / 'ckill.jsonl', 'w') as out:
    for j in range(J):
        R = read(T / f'res{j}'); ids = list(R)
        for i in ids:
            k = {}
            for t, (s, d, _) in R[i].items():
                if s != '0': k[t] = 'T' if s == 'sig14' else 'F' if s == '1' else 'H' if s == 'H' else 'C'
            out.write(json.dumps({'id': i, 'k': k}) + '\n'); n += 1; c += bool(k)
print(f'{n} faults run, {c} caught, at {time.time() - t0:.0f} s')
if K: (OUT / 'ctable.jsonl').unlink()
for f in OUT.glob('*.regions'): f.unlink()
