"""31 faults in the changed lines of control/reference.py and check_path, on the test files named: mut.py I N TESTFILE...  (each writes into the checkout and puts it back)"""
import subprocess,sys
from pathlib import Path
R,B='control/reference.py','control/balancer.py'
M=[
('over-min',R,'OVER_S = 20 * GRID_S','OVER_S = 2 * GRID_S'),
('at-neg',R,'0 <= h.at <= self.duration and','h.at <= self.duration and'),
('at-late',R,'0 <= h.at <= self.duration and','0 <= h.at and'),
('kicks-unheld',R,'for h in (*self.changes, *self.kicks):','for h in self.changes:'),
('changes-unheld',R,'for h in (*self.changes, *self.kicks):','for h in self.kicks:'),
('lap-unheld',R,'(*sum(c.terms, ()), c.lap)','sum(c.terms, ())'),
('terms-empty',R,'if not (c.terms and all(','if not (all('),
('own-lap',R,'2j * math.pi * k / c.lap\n','2j * math.pi * k / self.lap\n'),
('no-clip-low',R,'np.minimum(np.maximum((t - c.at) / c.over + 0.5, 0.0), 1.0)','np.minimum((t - c.at) / c.over + 0.5, 1.0)'),
('no-clip-high',R,'np.minimum(np.maximum((t - c.at) / c.over + 0.5, 0.0), 1.0)','np.maximum((t - c.at) / c.over + 0.5, 0.0)'),
('acc-cross',R,'a + dds * q + 2 * ds * qv + s * qa','a + dds * q + 2 * ds * qv'),
('acc-dds-sign',R,'a + dds * q +','a - dds * q +'),
('acc-dds-gone',R,'a + dds * q + 2 * ds * qv','a + 2 * ds * qv'),
('kick-early',R,'x = (t - k.at) / k.over + 1','x = (t - k.at) / k.over + 1.05'),
('kick-swap',R,'k.vx + 1j * k.vy','k.vy + 1j * k.vx'),
('kick-over-p',R,'p = p + by * k.over *','p = p + by *'),
('kick-one',R,'for k in self.kicks if kicked else ():','for k in self.kicks[:1] if kicked else ():'),
('change-first',R,'changes=(*self.changes, Change(','changes=(*self.changes[:0], Change('),
('kick-replaces',R,'kicks=(*self.kicks, Kick(','kicks=(*self.kicks[:0], Kick('),
('stop-lap',R,'at - until), now.lap)','at - until), self.lap)'),
('back-lap',R,'now.lap, -2 * at), now.lap)','now.lap, -2 * at), self.lap)'),
('later-sign',R,'2j * math.pi * k * by / lap','-2j * math.pi * k * by / lap'),
('asks-end',R,'np.arange(0.0, p.duration + GRID_S, GRID_S)','np.arange(0.0, p.duration / 2, GRID_S)'),
('asks-unkicked',R,'r, v, a = p.at(t)\n','r, v, a = p.at(t, kicked=False)\n'),
('asks-grid',R,'GRID_S = 2e-3','GRID_S = 2e-2'),
('check-no-accel',R,'        ("accel", a_cap, "mm/s²", "of acceleration, more than the tilt cap gives"),\n',''),
('check-no-reach',R,'        ("reach", reach, "mm", "from the centre, past the reach"),\n',''),
('check-slack',R,'<= cap:\n','<= cap * 1.05:\n'),
('ramp-any',R,'and 2 * OVER_S <= 2 * self.ramp','and 0 < 2 * self.ramp'),
('law-cap',B,'check(path, self.a_cap, reach)','check(path, G_MM, reach)'),
('law-nocheck',B,'        check(path, self.a_cap, reach)\n','        pass\n'),
]
T=sys.argv[3:]
i,n=map(int,sys.argv[1:3])
for name,f,old,new in M[i::n]:
    p=Path(f); t=p.read_text(); c=t.count(old)
    if c!=1: print(name,'TEXT x',c); continue
    try:
        p.write_text(t.replace(old,new)); r=subprocess.run([sys.executable,'-m','pytest','-q','-x','-p','no:cacheprovider',*T],capture_output=True,text=True)
    finally: p.write_text(t)
    first=next((l.split(' - ')[0][:150] for l in r.stdout.splitlines() if l.startswith(('FAILED','ERROR'))),'')
    print(name,'SURVIVED' if r.returncode==0 else f'killed rc{r.returncode}',first,flush=True)
