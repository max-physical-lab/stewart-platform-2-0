"""Throw-away: which tests go red for which fault. Repo root, after rsmut.py: python rskill.py OUTDIR K N [regex on the table's `set kind file fn`]
Shard K of N of the faults (in a fixed random order); BUDGET s of runs; TESTS regex on `binary::test` (NOT: regex left out). Writes OUTDIR/kill.jsonl, reach.json, base.json."""
import collections, concurrent.futures as cf, gzip, json, os, pathlib, random, re, resource, signal, subprocess, sys, tempfile, time
OUT, K, N = pathlib.Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]); PICK = re.compile(sys.argv[4]) if len(sys.argv) > 4 else None
TESTS, NOT = re.compile(os.environ.get('TESTS', '')), re.compile(os.environ.get('NOT', '^$')); J = int(os.environ.get('J', 4))
t0 = time.time()
r = subprocess.run(['cargo', 'test', '--locked', '--manifest-path', 'rtcore/Cargo.toml', '--workspace', '--no-run', '--message-format=json'], capture_output=True, text=True)
if r.returncode: print(r.stderr[-3000:]); sys.exit(1)
exes = {}
for l in r.stdout.splitlines():
    m = json.loads(l)
    if m.get('reason') == 'compiler-artifact' and m['profile']['test'] and m.get('executable'):
        pkg = pathlib.Path(m['manifest_path']).parent; exes[f"{pkg.name}/{m['target']['name']}{'' if m['target']['kind'] != ['lib'] else '(lib)'}"] = (m['executable'], pkg)
print(f'build {time.time() - t0:.0f} s, {len(exes)} test programs', flush=True)
tests = {}
for name, (exe, pkg) in exes.items():
    for l in subprocess.run([exe, '--list', '--format', 'terse'], capture_output=True, text=True).stdout.splitlines():
        if l.endswith(': test'):
            t = f'{name}::{l[:-6]}'
            if TESTS.search(t) and not NOT.search(t): tests[t] = (exe, pkg, l[:-6])
def run(t, limit, **env):
    exe, pkg, n = tests[t]; a = time.time()
    def pre(): os.setsid(); resource.setrlimit(resource.RLIMIT_AS, (6 << 30, 6 << 30)); resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    p = subprocess.Popen([exe, '--exact', n, '--test-threads=1'], cwd=pkg, env={**os.environ, 'CARGO_MANIFEST_DIR': str(pkg), 'RUST_BACKTRACE': '0', **env}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=pre)
    try: c = p.wait(limit); s = '' if c == 0 else 'F' if c == 101 else 'C'
    except subprocess.TimeoutExpired: s = 'T'
    try: os.killpg(p.pid, signal.SIGKILL)
    except OSError: pass
    p.wait(); return s, time.time() - a
tmp = pathlib.Path(tempfile.mkdtemp()); names = sorted(tests)
def base(i):
    f = tmp / f'r{i}'; s, d = run(names[i], 120, TRS_REACH=str(f)); s2, d2 = run(names[i], 120)
    return names[i], s or s2, max(d, d2), sorted({int(x) for x in f.read_text().split()}) if f.exists() else []
with cf.ThreadPoolExecutor(J) as ex: B = list(ex.map(base, range(len(names))))
bad = [(n, s) for n, s, _, _ in B if s]; dur = {n: d for n, s, d, _ in B if not s}; reach = collections.defaultdict(list)
for n, s, d, ids in B:
    if not s:
        for i in ids: reach[i].append(n)
json.dump({'bad': bad, 'dur': dur}, open(OUT / 'base.json', 'w'), indent=0)
if K == 0:
    with gzip.open(OUT / 'reach.json.gz', 'wt') as f: json.dump({n: ids for n, s, _, ids in B}, f)
print(f'{len(names)} tests, red without a fault {bad}, {sum(dur.values()):.1f} s of runs, at {time.time() - t0:.0f} s; slowest', sorted(((round(d, 2), n) for n, d in dur.items()), reverse=True)[:12], flush=True)
rows = [json.loads(l) for l in open(OUT / 'table.jsonl')] if (OUT / 'table.jsonl').exists() else [json.loads(l) for l in open(os.environ['TABLE'])]
if PICK: rows = [x for x in rows if PICK.search(f"{x['set']} {x['kind']} {x['file']} {x['fn']}")]
random.Random(7).shuffle(rows); at = K * len(rows) // N; rows = rows[at:] + rows[:at]   # a shard goes on from its place until its time ends
end = t0 + float(os.environ.get('BUDGET', 280)); out = open(OUT / 'kill.jsonl', 'w'); n = c = 0
def one(x):
    if time.time() > end: return None
    ts = sorted(reach.get(x['base'], []), key=dur.get); k = {}; hang = 0
    for j, t in enumerate(ts):
        s, d = run(t, max(3.0, 8 * dur[t] + 1), TRS_M=str(x['id']))
        if s: k[t] = s
        hang = hang + 1 if s == 'T' else 0
        if hang == 3: k.update({u: 'H' for u in ts[j + 1:]}); break
    return x['id'], len(ts), k
with cf.ThreadPoolExecutor(J) as ex:
    for z in ex.map(one, rows):
        if z is None: continue
        out.write(json.dumps({'id': z[0], 'reached': z[1], 'k': z[2]}) + '\n'); n += 1; c += bool(z[2])
out.close(); print(f'{n} of {len(rows)} faults run, {c} caught, at {time.time() - t0:.0f} s')
