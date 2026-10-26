"""One held serve with the filter's rest state traced (docs/rally.md §4.11):

    sh tools/lane.sh -m 1.5 1 uv run python -m rally.restprobe 2004 3 [--hits 3] [--over cam_deg=1]

Every 10th frame at rest (and the frame it is left on): the frames kept, χ²/dof of the last WINDOW about their mean against
the gate's, the noise scale in use, the z σ."""

from __future__ import annotations

import argparse
from dataclasses import replace

from balance.wall import Wall
from host import wallrest
from host.rallier import RSPEC

from . import draw, trial
from .bench import AZ, D, H
from .orbit import Setup


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed", type=int)
    ap.add_argument("hold", type=float)
    ap.add_argument("--hits", type=int, default=3)
    ap.add_argument("--over", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--spec", action="append", default=[], metavar="KEY=VALUE")
    a = ap.parse_args()
    over = {k: float(v) for k, v in (it.split("=", 1) for it in a.over)}
    spec = {k: float(v) for k, v in (it.split("=", 1) for it in a.spec)}
    wall = Wall(distance=D, azimuth=AZ)
    truth, cam, level, tw, serve = draw.ball_camera(a.seed, {}, wall)
    tw, world = draw.machine(a.seed, {}, tw, True)
    cam, tw, world = draw.over(a.seed, over, cam, tw, world, wall)
    print("camera noise_px", round(cam.noise_px, 2))
    orig = wallrest.Rest._rest_frame

    def traced(self, t, z, Rm):
        orig(self, t, z, Rm)
        k = self._rk
        if k > 3 and (k % 10 == 0 or not self.rest) and self.rest_stats["begin"] == 1 and self.n < 400:
            m = self._rest_mean()
            print(f"k {k:3d} {'rest' if self.rest else 'LEFT'} chi2/dof {m[2] / max(m[3], 1):.2f} gate/dof "
                  f"{wallrest.gate(max(m[3], 3)) / max(m[3], 3):.2f} scale {self._rest_scale():.0f} t {t:.3f} "
                  f"sd_z {self._rR[k - 1][2, 2] ** .5:.1f} stats {self.rest_stats}")

    wallrest.Rest._rest_frame = traced
    st = Setup(wall, H)
    p, runner, rally = trial.setup(st, truth=truth, wall=tw, camera=cam, spec=replace(RSPEC, **spec), seed=a.seed,
                                   level=level, planner="tick", world=world)
    out, _ = trial._run(p, runner, rally, st, tw, serve, a.hits, 20.0, False, True, a.hold)
    print(out["hits"], out["end"], getattr(rally.flight, "rest_stats", None), "plans", out["plans"], "failed", out["failed"])


if __name__ == "__main__":
    main()
