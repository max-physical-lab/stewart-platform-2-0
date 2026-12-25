"""The tilts the new balance law asks of the plate in its own quick simulator, at the host's 120 Hz: lines `TEST-ball-seed t roll pitch`. streams.py OUT SEEDS TESTS TRUTHS"""
import sys
from multiprocessing import get_context
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
sys.path.insert(0, str(Path.cwd() / "lab"))


def job(a):
    import fast

    test, seed, truth = a
    rows, made = [], fast.make_law

    def told(name):
        law, new = made(name)
        kind = type(law)

        def call(self, t, est):
            pose = kind.__call__(self, t, est)
            if t >= len(rows) / 120:
                rows.append((t, float(pose[3]), float(pose[4])))
            return pose

        law.__class__ = type("Told", (kind,), {"__call__": call})
        return law, new

    fast.make_law = told
    v = fast.fly("main", test, seed, truth)
    return f"{test}-{truth}-{seed}", bool(v["ok"]), rows


if __name__ == "__main__":
    out, seeds, tests, truths = sys.argv[1:]
    jobs = [(t, s, b) for t in tests.split(",") for b in truths.split(",") for s in range(int(seeds))]
    with get_context("spawn").Pool(4) as pool, open(out, "w") as f:
        for name, ok, rows in pool.imap(job, jobs):
            speed = max((abs(b[k] - a[k]) / (b[0] - a[0]) for a, b in zip(rows, rows[1:]) for k in (1, 2)), default=0)
            print(name, "ok" if ok else "lost", len(rows), f"most {max(max(abs(r[1]), abs(r[2])) for r in rows):.1f} deg, {speed:.0f} deg/s")
            f.writelines(f"{name} {t:.5f} {r:.5f} {p:.5f}\n" for t, r, p in rows)
