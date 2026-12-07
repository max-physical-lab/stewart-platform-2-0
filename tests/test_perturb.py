"""evals/perturb.py: the truth off the nominal (the calibration sweeps' knobs)."""

from dataclasses import fields

import numpy as np
import pytest

from hw.ball import BALLS
from hw.camera import Camera
from evals.perturb import Perturb, host_camera, parse, truth_ball


def test_parse_reads_known_fields_and_refuses_the_rest():
    assert parse("") == Perturb() and parse("kp=1.2,stamp_ms=-5") == Perturb(kp=1.2, stamp_ms=-5.0)
    with pytest.raises(ValueError, match="not a Perturb field"):
        parse("kq=1")


def test_nothing_moved_is_the_nominal_object_and_a_move_is_a_new_ball():
    g = BALLS["golf"]
    assert truth_ball(g, Perturb()) is g  # the plant certifies caps for a ball of BALLS
    t = truth_ball(g, Perturb(ball_k=1.3, ball_mass=1.2, roll=3))
    assert (t.k, t.mass, t.roll) == pytest.approx((g.k * 1.3, g.mass * 1.2, g.roll * 3)) and t.radius == g.radius


def test_the_hosts_camera_is_the_truths_shifted_and_tilted(rig_json):
    cam = Camera(rig_json)
    assert host_camera(cam, Perturb()) is cam
    h = host_camera(cam, Perturb(cam_mm=3.0, cam_deg=1.0))
    assert h.eye - cam.eye == pytest.approx([3.0, 0.0, 0.0])
    assert np.degrees(np.arccos(h.dir @ cam.dir)) == pytest.approx(1.0) and abs(h.dir @ h.up) < 1e-12
    assert cam.eye is not h.eye and set(f.name for f in fields(Perturb)) >= {"kp", "kv", "td", "j0"}


def test_the_truths_backlash_is_beta_on_every_drive_of_cads_legs():
    from evals.perturb import plant_kwargs

    assert plant_kwargs(Perturb()) == {}
    kw = plant_kwargs(Perturb(lash=1.5))
    assert set(kw) == {"lash"} and kw["lash"] == pytest.approx(np.full(6, np.radians(1.5)))


def test_lash_is_validated_and_lash_known_needs_a_lash():
    import pytest

    from evals.perturb import parse

    assert parse("lash=1,lash_known=1").lash_known == 1.0
    for bad in ("lash=-1", "lash=nan", "lash=inf", "lash_known=1", "lash=1,lash_known=0.5"):
        with pytest.raises(ValueError):
            parse(bad)


def test_a_lash_sweeps_zero_baseline_draws_the_same_magnets_as_its_lash_rows():
    """#458: lash=0 is the lash rows' machine with no backlash, so its magnets are theirs (the controlled comparison); a run that names no lash keeps the plant's (0)."""
    from types import SimpleNamespace

    from evals.perturb import draw_magnets, parse

    def magnets(text: str, seed: int = 5) -> list[float]:
        plant = SimpleNamespace(drives=[SimpleNamespace(abs0=0.0) for _ in range(6)])
        draw_magnets(plant, parse(text), seed)
        return [d.abs0 for d in plant.drives]

    assert magnets("lash=0") == magnets("lash=1.2") == magnets("lash=1.2,lash_known=1") != [0.0] * 6
    assert magnets("lash=0", 6) != magnets("lash=0", 5)  # (per trial seed, as the rows draw them)
    assert magnets("") == magnets("kp=1.2") == [0.0] * 6
