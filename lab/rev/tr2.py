import sys; ARGV = list(sys.argv); import cases as c; sys.argv = ARGV
from loop import *
from collections import Counter
def one(b, i, mm, share, n0=0.25, secs=8.0):
    g = np.random.default_rng([i, 5]); r = Run(b, i, at=(60.0, 0.0), noise=n0); r.log = []
    def see(t, xy, n):
        bad = t > 1 and g.random() < share; a = g.uniform(0, 2 * math.pi)
        r.log.append((t, bad)); return [(t, xy + (mm * np.array([math.cos(a), math.sin(a)]) if bad else 0))]
    r.see = see; r.m = []
    ho = r.host
    def host(dt): ho(dt); r.m.append((*r.kf._m, r.kf.P[0,0], r.kf.P[2,2], r.kf.x[2] if r.kf.x is not None else 0))
    r.host = host
    return r.run(secs)
if __name__ == "__main__":
    b, mm, sh = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    i = int(b.strip("abcdefghijklmnopqrstuvwxyz")) if b != "golf" else 8
    r = one(b, i, mm, sh); q, m = r.a(), np.array(r.m); d = np.hypot(q[:,1], q[:,2]) * (q[:,0] > 1); k = int(np.argmax(d > 25)) or int(np.argmax(d))
    print("first beyond 25 mm (or the farthest) at", q[k,0], "worst", d.max())
    for j in range(max(0,k-120), k+10, 4):
        print("t %.3f x %6.1f %6.1f v %5.0f %5.0f | est %6.1f %6.1f v %5.0f %5.0f lies %d push %4.0f pull %5.0f %5.0f drag %4.0f | a %5.0f %5.0f | odd %.0f noise %.2f cnt %d sdx %.2f sdv %.0f" % (*q[j,[0,1,2,3,4,9,10,11,12,13,14,15,16,17,5,6]], m[j,6], math.sqrt(m[j,3]), m[j,4], math.sqrt(m[j,7]), math.sqrt(m[j,8])))
