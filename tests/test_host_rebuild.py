"""The live session across `npm run build`: what it keeps between machines
(an unpowered machine's fall, its factory calibration, the motion models) is
of one build (space/scene.py stamp); a rebuilt machine gets its own."""

import pytest

import host.live
from host.live import Live


def test_a_rebuilt_machine_falls_calibrates_and_plans_anew(rig_json, monkeypatch):
    built, planned, motion_ = ["a"], [], host.live.Motion
    monkeypatch.setattr(host.live, "stamp", lambda: tuple(built))
    monkeypatch.setattr(host.live, "Motion", lambda rig, rate: planned.append(rig) or motion_(rig, rate))
    s = Live(rig_json, lambda m: None, seed=0)  # cold: it falls, the factory calibrates it
    try:
        fell, cal, motion = s.landed["golf"], s.cal, s.motion
        s._build("golf", False)  # the same build: the same fall, calibration and models
        assert s.landed["golf"] is fell and s.cal is cal and s.motion is motion
        built[0] = "b"  # npm run build meanwhile
        s._build("golf", False)
        assert s.landed["golf"] is not fell and s.motion is not motion and s.built == ("b",)
        assert len(planned) == 2 and planned[-1] is s.plant.rig  # planned on the machine's own geometry
        assert s.cal is not cal and s.cal is not None and cal is not None and s.cal.land.tolist() == cal.land.tolist()  # re-measured (the same CAD here)
        kept = (s.built, s.landed, s.cal, s.motion, s.plant, s.safety)
        built[0] = "c"

        def broken(_ball):
            raise RuntimeError("the fit failed")
        monkeypatch.setattr(host.live, "lag", broken)
        with pytest.raises(RuntimeError, match="fit failed"):
            s._build("golf", False)  # all or nothing: the machine of build b stays whole
        assert all(a is b for a, b in zip((s.built, s.landed, s.cal, s.motion, s.plant, s.safety), kept, strict=True))
    finally:
        s.stop()
