"""Throw-away: leave out the planted C faults that do not compile (syntax check only, nothing built). Repo copy root: python cfix.py ROOT TABLE DROP PRISTINE"""
import json, pathlib, re, shutil, subprocess, sys
ROOT, TABLE, DROP, PRI = map(pathlib.Path, sys.argv[1:5]); H = pathlib.Path(__file__).resolve().parent
drop = set(json.load(open(DROP))) if DROP.exists() else set()
G = ROOT / 'firmware/g474'
for turn in range(25):
    shutil.rmtree(ROOT / 'firmware', ignore_errors=True); shutil.copytree(PRI / 'firmware', ROOT / 'firmware'); json.dump(sorted(drop), open(DROP, 'w'))
    r = subprocess.run([sys.executable, str(H / 'cmut.py'), str(ROOT), str(TABLE), str(DROP)], capture_output=True, text=True)
    if r.returncode: sys.exit(r.stderr)
    reg = json.load(open(str(TABLE) + '.regions')); bad = set(); left = []
    units = sorted(G.glob('core/*.c')) + [G / 'test' / x for x in ('ut_pwm_hal.c', 'ut_mpwr_hal.c', 'ut_halt_hal.c', 'ut_dcmp.c', 'ut_probe.c', 'ut_isr.c')] + sorted((ROOT / 'firmware/esp32c3-link/test').glob('*.c'))
    for u in units:
        o = subprocess.run(['cc', '-std=gnu11', '-w', '-ferror-limit=0', '-fsyntax-only', '-I' + str(G / 'core'), '-I' + str(ROOT / 'firmware/common'), '-I' + str(G / 'test'), '-I' + str(G / 'include'), str(u)], capture_output=True, text=True).stderr
        for m in re.finditer(r'(?m)^(\S+?):(\d+):(\d+): (?:fatal )?error: (.*)', o):
            q = str(pathlib.Path(m[1]).resolve().relative_to(ROOT.resolve())); src = pathlib.Path(m[1]).read_bytes().split(b'\n')
            k = 0 if q not in reg else 1   # `#line 1` hides the two head lines
            at = sum(len(x) + 1 for x in src[:int(m[2]) - 1 + 2 * k]) + int(m[3]) - 1
            hit = [(e - a, i) for a, e, i in reg.get(q, []) if a <= at <= e]
            if hit: w = min(hit)[0]; bad |= {i for l, i in hit if l == w}
            else: left.append((q, m[2], m[3], m[4][:120]))
    print(f'turn {turn}: {r.stdout.strip()} out {len(bad)} outside {len(left)}', left[:3], flush=True)
    if not bad: break
    drop |= bad
json.dump(sorted(drop), open(DROP, 'w')); print('left out', len(drop))
