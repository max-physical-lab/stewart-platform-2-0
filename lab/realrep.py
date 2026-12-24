"""How much of the REAL ball's error off a repeated path comes back every lap: python lab/realrep.py TAPE...  (recordings: on our own machines only)
Per run: rms off the path over whole laps at full size; the part that is the same every lap and the part that is not (unbiased by the number of laps); the same
after the lag and with each harmonic of the lap; and the best a lap memory of 2 Hz could do, tested on the lap it did not see."""
import sys, os, math
sys.path.insert(0, os.getcwd())
import numpy as np
from bench import ballrun, inputs
from host.tapes import tape
from control.balltests import Program
from hw.ball import BALLS
rows = {}
for name in sys.argv[1:]:
    file, rig, cam = inputs.of(name, None, None)
    d = ballrun.read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), BALLS["tennis"].radius * 1000)
    kept = tape.run_meta(d.document.header)["test"]; p = Program.from_dict(kept["program"]); t = d.t - kept["t0"]; T, ramp = p.path.lap, p.path.ramp
    ok = np.isfinite(d.xy[:, 0]); g = np.linspace(ramp, ramp + T, 241)[:-1] - ramp
    L = int((p.path.duration - 2 * ramp) // T); E = []
    for n in range(L):
        q = ramp + n * T + g; xy = np.stack([np.interp(q, t[ok], d.xy[ok, i]) for i in (0, 1)], 1); e = xy - p.path.at(q)[0]; r, v, _ = p.path.at(q)
        u = r[:, 0] + 1j * r[:, 1]; E.append((e[:, 0] + 1j * e[:, 1]) * np.conj(u) / np.abs(u))  # outward + i along the way (a circle's own frame)
    E = np.array(E); tot = np.mean(np.abs(E) ** 2); m = E.mean(0); oth = (np.abs(E - m) ** 2).mean() * L / (L - 1); same = max(tot - oth, 0.0)
    F = np.fft.fft(E, axis=1) / E.shape[1]; H = int(2.0 * T)
    left = []
    for n in range(L):
        c = F[[i for i in range(L) if i != n]].mean(0); keep = np.zeros(E.shape[1], bool); keep[: H + 1] = True; keep[-H:] = True
        left.append(np.mean(np.abs(E[n] - np.fft.ifft(np.where(keep, c, 0)) * E.shape[1]) ** 2))
    k = [0, 1, -1, 2, -2, 3, -3]
    print(f"{name.split('/')[-1][:14]} {p.test} lap {T} s, {L} laps: rms each {[round(float(np.sqrt(np.mean(np.abs(e)**2))), 1) for e in E]} all {math.sqrt(tot):.1f} | same every lap {math.sqrt(same):.1f} | not {math.sqrt(oth):.1f} | left on an unseen lap with the others' mean (to 2 Hz) {math.sqrt(np.mean(left)):.1f} | mean outward {m.mean().real:.1f} along {m.mean().imag:.1f} | size by turns a lap {dict(zip(k, [round(float(abs(F.mean(0)[i])), 1) for i in k]))}", flush=True)
    rows.setdefault(p.test, []).append((tot, oth, same, np.mean(left)))
for k, v in rows.items():
    a = np.array(v); print(k, len(v), "runs, rms: all %.1f, not the same %.1f, same %.1f, left on an unseen lap %.1f" % tuple(np.sqrt(a.mean(0))))
