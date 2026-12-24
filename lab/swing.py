"""LAB. How much the plate moves while a ball is held at the centre: python lab/swing.py FILE.npz… (lab/hub.py's R runs). One line a run and the sums.
swing: 99th percentile (deg) of how far the tilt is off its mean, from 7 s to 18 s of the 20;
Hz: the strongest frequency; ball: 99 % and median mm off the target."""
import sys
import numpy as np

rows = []
for f in sys.argv[1:]:
    z = np.load(f)
    t, pose, ball = z["t"], z["pose"].astype(float), z["ball"]
    if not len(ball):
        print(f, "no ball"); continue
    a, b = 7.0, 18.0
    w = (t - t[0] >= a) & (t - t[0] <= b)
    if w.sum() < 400:
        print(f, "too short", t[-1] - t[0]); continue
    p = pose[w] - pose[w].mean(0)
    swing = float(np.percentile(np.hypot(*p.T), 99))
    dt = float(np.median(np.diff(t[w])))
    g = np.arange(t[w][0], t[w][-1], 0.005)
    q = np.stack([np.interp(g, t[w], p[:, i]) for i in (0, 1)])
    F = np.abs(np.fft.rfft(q * np.hanning(len(g)))) ** 2
    hz = np.fft.rfftfreq(len(g), 0.005)
    k = hz > 0.4
    top = float(hz[k][F.sum(0)[k].argmax()])
    u = (ball[:, 0] >= a) & (ball[:, 0] <= b)
    d = np.hypot(ball[u, 1], ball[u, 2])
    rows.append((swing, top, np.nanpercentile(d, 99), np.nanmedian(d)))
    print(f.split("/")[-1], f"swing {swing:.2f} deg at {top:.2f} Hz, ball {rows[-1][2]:.1f} / {rows[-1][3]:.1f} mm")
R = np.array(rows)
if len(R):
    print(f"runs {len(R)}: swing > 2 deg in {(R[:, 0] > 2).sum()}, > 1 deg in {(R[:, 0] > 1).sum()}, > 0.5 deg in {(R[:, 0] > 0.5).sum()}; swing p50 {np.median(R[:, 0]):.2f} max {R[:, 0].max():.2f} deg; ball 99 % p50 {np.median(R[:, 2]):.1f} max {R[:, 2].max():.1f} mm, median off p50 {np.median(R[:, 3]):.1f} max {R[:, 3].max():.1f} mm")
