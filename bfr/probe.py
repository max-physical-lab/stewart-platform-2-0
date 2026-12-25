"""Old and new ball detector on the same drawn pictures: probe.py OUT_DIR FAMILY FIRST COUNT (a reader's probe of #2019, not product code)."""
import json, os, sys, time
from pathlib import Path

sys.path.insert(0, os.getcwd())
import cv2, numpy as np

cv2.setNumThreads(1)
from bench.detecteval import load_detect
from vision import synth, cli
from vision.validate import camera

OUT, FAM, FIRST, COUNT = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
OUT.mkdir(parents=True, exist_ok=True)
CAM = camera()
MODS = [load_detect(Path("bfr/detect_old.py")), load_detect(Path("bfr/detect_new.py"))]
RADII = (20.0, 21.336, 33.5)
R0, X0 = synth.level_plate(CAM)
V, U = np.mgrid[0 : CAM.h, 0 : CAM.w].astype(np.float32)
DETS = {}


def dets(radius):
    if radius not in DETS:
        g = cli.ball_gate(CAM, radius)
        DETS[radius] = [m.Detector(m.DetectorSpec(**g), CAM.f, (CAM.cx, CAM.cy)) for m in MODS]
    return DETS[radius]


def poly(img, pts, level):
    m = np.zeros(img.shape, np.uint8)
    cv2.fillPoly(m, [np.round(np.asarray(pts) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    a = m.astype(np.float32) / 255
    img[:] = img * (1 - a) + level * a


def line(img, p, q, w, level):
    m = np.zeros(img.shape, np.uint8)
    cv2.line(m, tuple(int(x * 16) for x in p), tuple(int(x * 16) for x in q), 255, max(1, int(w)), cv2.LINE_AA, 4)
    a = m.astype(np.float32) / 255
    img[:] = img * (1 - a) + level * a


def disc(img, c, r, level, soft=0.5):
    a = np.clip((r - np.hypot(U - c[0], V - c[1])) / (2 * soft) + 0.5, 0, 1)
    img[:] = img * (1 - a) + level * a


def ring(img, c, r0, r1, level, a0=0.0, arc=360.0):
    d = np.hypot(U - c[0], V - c[1])
    a = np.clip(d - r0 + 0.5, 0, 1) * np.clip(r1 - d + 0.5, 0, 1)
    if arc < 360:
        a = a * (((np.degrees(np.arctan2(V - c[1], U - c[0])) - a0) % 360) < arc)
    img[:] = img * (1 - a) + level * a


def plate_px(x, y):
    return CAM.project(X0 + np.array([x, y, CAM.plate_top]), R0)


def rail(img, r0, r1, level):
    t = np.linspace(0, 2 * np.pi, 180, endpoint=False)
    a = np.array([plate_px(r1 * np.cos(s), r1 * np.sin(s)) for s in t])
    b = np.array([plate_px(r0 * np.cos(s), r0 * np.sin(s)) for s in t])
    m = np.zeros(img.shape, np.uint8)
    cv2.fillPoly(m, [np.round(a * 16).astype(np.int32), np.round(b * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    k = m.astype(np.float32) / 255
    img[:] = img * (1 - k) + level * k


def mosaic(img, rng, n, lo, hi):
    for _ in range(n):
        c = rng.uniform((0, 0), (CAM.w, CAM.h))
        k = rng.integers(3, 6)
        t = np.sort(rng.uniform(0, 2 * np.pi, k))
        r = rng.uniform(40, 350)
        poly(img, c + r * np.column_stack([np.cos(t), np.sin(t)]), rng.uniform(lo, hi))


def hand(img, rng, at, r):
    t = rng.uniform(0, 2 * np.pi)
    level = rng.uniform(0.35, 0.95)
    e = np.array([np.cos(t), np.sin(t)])
    n = np.array([-e[1], e[0]])
    for k in range(rng.integers(1, 5)):
        side = (k - 1.5) * rng.uniform(28, 45)
        tip = at + e * r * rng.uniform(0.6, 1.1) + n * side
        line(img, tip, tip + e * 700, rng.uniform(24, 46), level * rng.uniform(0.85, 1.1))


def draw(i):
    rng = np.random.default_rng([i, sum(map(ord, FAM))])
    radius = RADII[rng.integers(3)]
    g = rng.uniform(0.06, 1.0)
    A = rng.uniform(0.05, 1.4)
    amb = rng.uniform(0.35, 1.0)
    rr = rng.uniform(0, 85)
    th = rng.uniform(0, 2 * np.pi)
    vel, expo = np.zeros(3), 0.002
    if FAM == "dark":
        A, g = rng.uniform(0.03, 0.2), rng.uniform(0.3, 1.1)
    if FAM in ("shiny",):
        radius, A, g = RADII[rng.integers(2)], rng.uniform(0.4, 1.3), rng.uniform(0.05, 0.6)
    if FAM in ("tennis", "motion", "hand", "rail", "leg", "edge", "glare"):
        A, g = rng.uniform(0.35, 0.9), rng.uniform(0.05, 0.9)
    if FAM == "tennis":
        radius = 33.5
    faint = None
    if FAM in ("prints", "ring"):
        faint = rng.choice([-1, 1]) * rng.uniform(12, 90) / 255
        g = rng.uniform(0.2, 0.7)
        A, amb = max(0.02, g + faint), 1.0
    if FAM == "rail":
        rr = rng.uniform(75, 100)
    xy = np.array([rr * np.cos(th), rr * np.sin(th)])
    if FAM == "edge":
        side = rng.integers(4)
        xy = np.array([rng.uniform(-60, 60), rng.uniform(-60, 60)])
        far = rng.uniform(95, 135) if side < 2 else rng.uniform(70, 105)
        xy[0 if side < 2 else 1] = far * (1 if side % 2 else -1)
    c = X0 + np.array([xy[0], xy[1], CAM.plate_top + radius])
    px, d = synth.truth(CAM, R0, c, radius)
    r = d / 2
    img = synth._ceiling(CAM.w, CAM.h, int(rng.integers(8)), g).copy()
    if FAM == "mosaic":
        mosaic(img, rng, int(rng.integers(8, 40)), 0.0, 1.1)
    elif rng.random() < 0.5 and FAM not in ("prints", "ring"):
        mosaic(img, rng, int(rng.integers(1, 5)), max(0, g - 0.25), g + 0.25)
    if FAM == "hand" and rng.random() < 0.5:
        hand(img, rng, px, r)
    under = img.copy()
    im = synth.Imaging(ball_albedo=float(A), ambient=float(amb))
    if FAM != "empty":
        if FAM == "motion":
            a = rng.uniform(0, 2 * np.pi)
            speed, expo = rng.uniform(200, 2000), rng.uniform(0.001, 0.006)
            vel = speed * np.array([np.cos(a), np.sin(a), 0])
        L = float(np.hypot(*(CAM.project(c + vel * expo / 2, R0) - CAM.project(c - vel * expo / 2, R0))))
        k = max(1, int(np.ceil(L)) | 1)
        acc = np.zeros_like(img)
        for s in (np.arange(k) + 0.5) / k - 0.5:
            one = under.copy()
            synth._sphere(CAM, R0, c + s * expo * vel, radius, one, False, im)
            acc += one
        img = acc / k
        if radius == RADII[1] and FAM != "ring":  # dimples
            bump = cv2.GaussianBlur(rng.normal(0, 1, img.shape).astype(np.float32), (0, 0), 3.0)
            img += np.where(np.hypot(U - px[0], V - px[1]) < 0.97 * r, 0.015 * bump / bump.std(), 0)
        if FAM == "shiny":
            for _ in range(rng.integers(1, 4)):
                t, q = rng.uniform(0, 2 * np.pi), rng.uniform(0.3, 0.97)
                p = px + q * r * np.array([np.cos(t), np.sin(t)])
                s = rng.uniform(1.5, 9)
                spot = rng.uniform(0.3, 1.2) * np.exp(-((U - p[0]) ** 2 + (V - p[1]) ** 2) / (2 * s * s))
                img += np.where(np.hypot(U - px[0], V - px[1]) < r, spot, 0)
    else:
        L = 0.0
        for _ in range(rng.integers(1, 5)):  # stickers and screws: round things that are no ball
            p, q = rng.uniform((100, 100), (CAM.w - 100, CAM.h - 100)), rng.uniform(20, 75)
            lo, hi = rng.uniform(0.02, 0.4), rng.uniform(0.5, 1.1)
            lo, hi = (lo, hi) if rng.random() < 0.5 else (hi, lo)
            disc(img, p, q, lo)
            disc(img, p, q * rng.uniform(0.3, 0.92), hi)
            if rng.random() < 0.5:
                disc(img, p, q * rng.uniform(0.1, 0.28), lo)
    if FAM in ("rail", "empty"):
        w = rng.uniform(3, 8)
        r0 = rng.uniform(112, 128)
        rail(img, r0, r0 + w, rng.choice([0.04, 0.9, 1.1, rng.uniform(0, 1.1)]))
    if FAM == "leg":
        for _ in range(rng.integers(1, 3)):
            t = rng.uniform(0, 2 * np.pi)
            e = np.array([np.cos(t), np.sin(t)])
            n = np.array([-e[1], e[0]])
            q, w = px + e * r * rng.uniform(0.55, 1.05), rng.uniform(30, 110)
            poly(img, [q + n * w, q + e * 300 + n * w, q + e * 300 - n * w, q - n * w], rng.uniform(0, 1.1))
    if FAM == "glare":
        t = rng.uniform(0, 2 * np.pi)
        p = px + r * rng.uniform(0.6, 1.2) * np.array([np.cos(t), np.sin(t)])
        s = rng.uniform(8, 45)
        img += rng.uniform(0.2, 1.2) * np.exp(-((U - p[0]) ** 2 + (V - p[1]) ** 2) / (2 * s * s))
        a = rng.uniform(0, np.pi)
        e = 300 * np.array([np.cos(a), np.sin(a)])
        line(img, p - e, p + e, rng.uniform(3, 14), rng.uniform(0.8, 1.2))
    if FAM == "hand":
        hand(img, rng, px, r)
    if FAM in ("prints", "motion"):
        for _ in range(rng.integers(3, 14)):
            t, a = rng.uniform(0, 2 * np.pi), rng.uniform(0, np.pi)
            p = px + r * rng.uniform(0, 1.3) * np.array([np.cos(t), np.sin(t)])
            e = rng.uniform(20, 400) * np.array([np.cos(a), np.sin(a)])
            line(img, p - e, p + e, rng.uniform(2, 11), rng.choice([0.03, 1.05]))
    if FAM == "ring":
        w, off = rng.uniform(2, 10), rng.uniform(0, 8)
        at = px + rng.normal(0, 1.5, 2)
        lv, arc, a0 = rng.choice([0.03, 1.05]), rng.uniform(60, 360), rng.uniform(0, 360)
        if rng.random() < 0.5:
            ring(img, at, r + off, r + off + w, lv, a0, arc)
        else:
            ring(img, at, r - off - w, r - off, lv, a0, arc)
    img = cv2.GaussianBlur(img.astype(np.float32), (0, 0), rng.uniform(0.5, 1.2))
    img = synth._sharpened(img, float(rng.choice([1.05, 1.05, 1.05, 1.6])))
    f = np.clip(img, 0, 1) * 255 + rng.normal(0, 1.6, img.shape)
    f = np.clip(np.rint(f), 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        f = cv2.imdecode(cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 90])[1], cv2.IMREAD_GRAYSCALE)
    return rng, f, px, d, radius, dict(A=float(A), g=float(g), L=L, radius=radius, r=float(rr))


def halo(det, f, px, d):
    """The strongest edge of the other sign within 5 px outside and inside the limb, as a share of the limb: median and 95 % over rays."""
    x0, y0 = max(0, int(px[0] - d)), max(0, int(px[1] - d))
    p = cv2.GaussianBlur(f[y0 : y0 + int(2 * d), x0 : x0 + int(2 * d)].astype(np.float32), (0, 0), 0.6)
    gr = (cv2.Sobel(p, cv2.CV_32F, 1, 0, scale=1 / 8), cv2.Sobel(p, cv2.CV_32F, 0, 1, scale=1 / 8))
    k = np.hypot(CAM.f, np.hypot(px[0] - CAM.cx, px[1] - CAM.cy)) / CAM.f
    phi = np.arctan2(px[1] - CAM.cy, px[0] - CAM.cx)
    rad = 1 / np.hypot(np.cos(det._ang - phi) / (k * d / 2), np.sin(det._ang - phi) / (d / 2))
    q = np.arange(-7.5, 7.51, 0.25)
    s, _ = det._radial(gr, px[0] - 0.5 - x0, px[1] - 0.5 - y0, rad[:, None] + q[None])
    out = []
    for z in s:
        w = np.flatnonzero(np.abs(q) <= 2)
        j = w[np.abs(z[w]).argmax()]
        if abs(z[j]) < 6:
            continue
        o = -z * np.sign(z[j])
        out.append((o[j : j + 21].max() / abs(z[j]), o[max(0, j - 20) : j + 1].max() / abs(z[j])))
    return np.array(out)


if want := os.environ.get("SHEET"):  # SHEET=1: the pictures themselves, both outlines drawn (red old, green new, from the near prior)
    tiles = []
    for i in map(int, sys.argv[5].split(",")) if len(sys.argv) > 5 else range(FIRST, FIRST + COUNT):
        rng, f, px, d, radius, info = draw(i)
        near = (px[0] + rng.normal(0, 1), px[1] + rng.normal(0, 1), d * (1 + rng.normal(0, 0.005)))
        s = cv2.cvtColor(f, cv2.COLOR_GRAY2BGR)
        for det, col in zip(dets(radius), ((0, 0, 255), (0, 255, 0))):
            r = det.detect(f, None if want == "search" else near)
            if r is not None:
                cv2.ellipse(s, (tuple(float(x) - 0.5 for x in r.center), (r.axes[0], r.axes[1]), r.angle), col, 1, cv2.LINE_AA)
        h = 170
        s = cv2.copyMakeBorder(s, h, h, h, h, cv2.BORDER_CONSTANT)
        u, v = int(px[0]), int(px[1])
        s = s[v : v + 2 * h, u : u + 2 * h].copy()
        cv2.putText(s, f"{FAM} {i}", (5, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        tiles.append(s)
    while len(tiles) % 6:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(str(OUT / f"sheet-{FAM}.png"), np.vstack([np.hstack(tiles[k : k + 6]) for k in range(0, len(tiles), 6)]))
    raise SystemExit
rows, cpu = [], {}
h_out = []
T0, BUDGET = time.monotonic(), float(os.environ.get("BUDGET", "1e9"))
for i in range(FIRST, FIRST + COUNT):
    if time.monotonic() - T0 > BUDGET:
        break
    rng, f, px, d, radius, info = draw(i)
    D = dets(radius)
    pri = {
        "near": (px[0] + rng.normal(0, 1), px[1] + rng.normal(0, 1), d * (1 + rng.normal(0, 0.005))),
        "far": (px[0] + rng.uniform(-6, 6), px[1] + rng.uniform(-6, 6), d * (1 + rng.uniform(-0.03, 0.03))),
        "search": None,
    }
    if FAM == "empty":
        pri = {"search": None}
    rec = dict(i=i, **info, px=[float(x) for x in px], d=float(d))
    for how, p in pri.items():
        for w, det in zip(("old", "new") if i % 2 else ("new", "old"), D if i % 2 else D[::-1]):
            t0 = time.process_time()
            got = det.detect(f, p)
            cpu.setdefault(f"{how}-{w}", []).append(1e3 * (time.process_time() - t0))
            rec[f"{how}-{w}"] = None if got is None else [float(np.hypot(*(got.px - px))), float(got.d_px - d), got.conf, got.mode, float(got.px[0]), float(got.px[1]), got.d_px]
    if FAM in ("tennis", "shiny", "dark", "open") and i % 4 == 0:
        h_out.append(halo(D[1], f, px, d))
    rows.append(rec)
(OUT / f"{FAM}-{FIRST}.json").write_text(json.dumps(dict(rows=rows, cpu={k: [float(np.median(v)), float(np.percentile(v, 95))] for k, v in cpu.items()}, halo=np.concatenate(h_out).round(4).tolist() if h_out else [])))
print(FAM, FIRST, len(rows), {k: round(float(np.median(v)), 2) for k, v in cpu.items()})
