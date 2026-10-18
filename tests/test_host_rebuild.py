"""The live session across `npm run build`: what it keeps between machines
(an unpowered machine's fall, its factory calibration, the motion models) is
of one build (space/scene.py stamp); a rebuilt machine gets its own."""

import host.live
from host.live import Live


def test_a_rebuilt_machine_falls_calibrates_and_plans_anew(rig_json, monkeypatch):
    built = ["a"]
    monkeypatch.setattr(host.live, "stamp", lambda: tuple(built))
    s = Live(rig_json, lambda m: None, seed=0)  # cold: it falls, the factory calibrates it
    try:
        fell, cal, motion = s.landed["golf"], s.cal, s.motion
        s._build("golf", False)  # the same build: the same fall, calibration and models
        assert s.landed["golf"] is fell and s.cal is cal and s.motion is motion
        built[0] = "b"  # npm run build meanwhile
        s._build("golf", False)
        assert s.landed["golf"] is not fell and s.motion is not motion and s.built == ("b",)
        assert s.cal is not cal and s.cal.land.tolist() == cal.land.tolist()  # re-measured (the same CAD here)
    finally:
        s.stop()
