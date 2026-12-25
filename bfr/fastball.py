"""Old and new ball detector on drawn balls smeared 4 to 16 px by their speed, 12 sample sets a picture: fastball.py OUT_DIR FIRST STEP COUNT (a reader's probe of #2019, not product code)."""
import json, os, sys, time, traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.getcwd())
import cv2, numpy as np

cv2.setNumThreads(1)
from bench.detecteval import load_detect
from vision import cli
from vision.validate import camera

OUT, FIRST, STEP, COUNT = Path(sys.argv[1]), *map(int, sys.argv[2:5])
OUT.mkdir(parents=True, exist_ok=True)
CAM, SETS, EXPO = camera(), 12, 0.004
OLD, NEW = (load_detect(HERE / f"detect_{w}.py") for w in ("old", "new"))
synth = load_detect(HERE / "synth_new.py")
R0, X0 = synth.level_plate(CAM)
BASE = OLD.TRIPLES
assert np.array_equal(BASE, NEW.TRIPLES)
SAMPLES = [BASE] + [np.random.default_rng(100 + s).random(BASE.shape) for s in range(1, SETS)]
DETS = {}


def dets(radius):
    if radius not in DETS:
        g = cli.ball_gate(CAM, radius)
        DETS[radius] = [m.Detector(m.DetectorSpec(**g), CAM.f, (CAM.cx, CAM.cy)) for m in (OLD, NEW)]
    return DETS[radius]


def shape(img, level, paint):
    m = np.zeros(img.shape, np.uint8)
    paint(m)
    a = m.astype(np.float32) / 255
    img[:] = img * (1 - a) + level * a


def patches(img, rng, n, lo, hi):
    for _ in range(n):
        c, k, r = rng.uniform((0, 0), (CAM.w, CAM.h)), rng.integers(3, 6), rng.uniform(40, 350)
        t = np.sort(rng.uniform(0, 2 * np.pi, k))
        p = np.round((c + r * np.column_stack([np.cos(t), np.sin(t)])) * 16).astype(np.int32)
        shape(img, rng.uniform(lo, hi), lambda m: cv2.fillPoly(m, [p], 255, cv2.LINE_AA, 4))


def draw(i):
    rng = np.random.default_rng([i, 2019])
    kind = ("rig", "busy", "rig", "any")[i % 4]
    radius = 33.5 if kind != "any" else (20.0, 21.336, 33.5)[rng.integers(3)]
    A, g, amb = (rng.uniform(0.5, 0.7), rng.uniform(0.1, 0.35), rng.uniform(0.85, 1.0)) if kind != "any" else (rng.uniform(0.35, 0.9), rng.uniform(0.05, 0.9), rng.uniform(0.35, 1.0))
    rr, th, a, L = rng.uniform(0, 85), rng.uniform(0, 2 * np.pi), rng.uniform(0, 2 * np.pi), rng.uniform(4, 16)
    c = X0 + np.array([rr * np.cos(th), rr * np.sin(th), CAM.plate_top + radius])
    way = np.array([np.cos(a), np.sin(a), 0.0])
    px, d = synth.truth(CAM, R0, c, radius)
    ray = CAM.project(c + way, R0) - CAM.project(c - way, R0)
    path = way * L / (np.hypot(*ray) / 2)  # mm the ball moves while the shutter is open
    img = synth._ceiling.__wrapped__(CAM.w, CAM.h, int(rng.integers(8)), g).copy()
    if rng.random() < 0.5:
        patches(img, rng, int(rng.integers(1, 5)), max(0, g - 0.25), g + 0.25)
    im, k, acc = synth.Imaging(ball_albedo=float(A), ambient=float(amb)), int(np.ceil(L)) | 1, np.zeros_like(img)
    for s in (np.arange(k) + 0.5) / k - 0.5:
        one = img.copy()
        synth._sphere(CAM, R0, c + s * path, radius, one, False, im, 1)
        acc += one
    img = acc / k
    for _ in range(rng.integers(0, 3) if kind == "rig" else rng.integers(3, 14)):  # what is printed on the plate stands still
        t, b = rng.uniform(0, 2 * np.pi), rng.uniform(0, np.pi)
        p = px + d / 2 * rng.uniform(0, 1.3) * np.array([np.cos(t), np.sin(t)])
        e, w = rng.uniform(20, 400) * np.array([np.cos(b), np.sin(b)]), int(rng.uniform(2, 11))
        u, v = (tuple(int(x * 16) for x in q) for q in (p - e, p + e))
        shape(img, rng.choice([0.03, 1.05]), lambda m: cv2.line(m, u, v, 255, w, cv2.LINE_AA, 4))
    img = synth._sharpened(cv2.GaussianBlur(img.astype(np.float32), (0, 0), 0.7), 1.05)
    f = np.clip(np.rint(np.clip(img, 0, 1) * 255 + rng.normal(0, 1.6, img.shape)), 0, 255).astype(np.uint8)
    info = dict(i=i, kind=kind, A=float(A), g=float(g), L=float(L), radius=radius, speed=float(np.hypot(*path[:2]) / EXPO), d=float(d), mm=2 * radius / float(d))
    return rng, f, px, d, ray / np.hypot(*ray), info


rows, bad, ms = [], [], {}
T0, BUDGET = time.monotonic(), float(os.environ.get("BUDGET", "240"))
for i in range(FIRST, FIRST + STEP * COUNT, STEP):
    if time.monotonic() - T0 > BUDGET:
        break
    try:
        rng, f, px, d, e, rec = draw(i)
        priors = {
            "near": (px[0] + rng.normal(0, 1), px[1] + rng.normal(0, 1), d * (1 + rng.normal(0, 0.005))),
            "far": (px[0] + rng.uniform(-6, 6), px[1] + rng.uniform(-6, 6), d * (1 + rng.uniform(-0.03, 0.03))),
            "search": None,
        }
        for how, prior in priors.items():
            for s, sample in enumerate(SAMPLES):
                OLD.TRIPLES = NEW.TRIPLES = sample
                for w, det in list(zip(("old", "new"), dets(rec["radius"])))[:: 1 if s % 2 else -1]:
                    t = time.process_time()
                    got = det.detect(f, prior)
                    ms.setdefault(f"{how}-{w}", []).append(1e3 * (time.process_time() - t))
                    o = None if got is None else got.px - px
                    rec.setdefault(f"{how}-{w}", []).append(None if o is None else [round(float(o @ e), 3), round(float(o @ (-e[1], e[0])), 3), round(float(got.d_px - d), 3), round(float(got.conf), 3), got.mode])
        rows.append(rec)
    except Exception:
        bad.append((i, traceback.format_exc()))
(OUT / f"fast-{FIRST}.json").write_text(json.dumps(dict(rows=rows, bad=bad, ms={k: float(np.median(v)) for k, v in ms.items()})))
print("part", FIRST, "pictures", len(rows), "errors", len(bad), {k: round(float(np.median(v)), 2) for k, v in ms.items()}, "s", round(time.monotonic() - T0))
if bad:
    print(bad[0][1])
