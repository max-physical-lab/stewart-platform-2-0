"""lab/show.py FILE…: hunt.py's lines as a table"""
import json, sys
print(f"{'':44s} tennis: points G12  G   H   F  rail rest plate/90   rms | rand: points G12  G   H   F  rail rest  rms | free: points G12  G   H   F  rail rest plate/90  rms")
for f in sys.argv[1:]:
    for l in open(f):
        v = json.loads(l); t, r = v["tennis"], v["rand"]
        n = ",".join(f"{k}={x:g}" for k, x in v["law"].items()) if len(v["law"]) < 8 else f
        g = lambda q: " ".join(f"{100*q[k]:3.0f}" for k in ("G12", "G", "H", "F"))
        print(f"{n or 'base':44.44s} {100*t['points']:14.1f} {g(t)} {t['rails']:3d} {t['rest']:5.1f} {t['plate']:.2f}/{t['plate90']:.2f} {t['rms']:4.1f} | {100*r['points']:11.1f} {g(r)} {r['rails']:3d} {r['rest']:5.1f} {r['rms']:4.1f}" + ("" if "free" not in v else f" | {100*v['free']['points']:11.1f} {g(v['free'])} {v['free']['rails']:3d} {v['free']['rest']:5.1f} {v['free']['plate']:.2f}/{v['free']['plate90']:.2f} {v['free']['rms']:4.1f}"))
