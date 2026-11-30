"""The plant the shadow and the sim hub simulate (P2.10, 13 A8): nominal or calibrated; a calibrated plant is named by its version, the
hello carries it, and a floor measured on another plant is stale."""

from host.shadow import plantver
from host.cal.calfile import STEPS, CalFile, Outcome

FIT = {"rev": 7, "servo": {"kp": 100.0, "kv": 2.0, "td": 0.004}, "j0": 3e-5}
OTHER = {"rev": 8, "servo": {"kp": 120.0, "kv": 2.0, "td": 0.004}, "j0": 3e-5}


def test_a_calibrated_plant_is_not_the_nominal_one():
    assert plantver.version(None) == plantver.NOMINAL
    assert plantver.version(FIT).startswith("calibrated:") and plantver.version(FIT) != plantver.NOMINAL


def test_the_version_follows_the_fitted_drive_not_the_rev():
    assert plantver.version(FIT) == plantver.version({**FIT, "rev": 99})  # a rev that moves no servo number is the same plant
    assert plantver.version(FIT) != plantver.version(OTHER)


def test_the_hello_names_the_calibration_or_is_null():
    assert plantver.hello(None) is None
    h = plantver.hello(FIT)
    assert h == {"rev": 7, "servo_sha": plantver.version(FIT).split(":", 1)[1]}


def test_a_floor_measured_on_another_plant_is_stale():
    nominal_floor = {"plant": plantver.version(None), "floor_rms_rad": 0.01}
    assert plantver.floor_stale(None, FIT)  # no floor at all
    assert plantver.floor_stale(nominal_floor, FIT)  # measured nominal, now calibrated
    assert not plantver.floor_stale({"plant": plantver.version(FIT)}, FIT)
    assert not plantver.floor_stale(nominal_floor, None)
    assert plantver.floor_stale({"plant": plantver.version(FIT)}, OTHER)  # the fit moved: the floor is for the old plant


def test_the_calibrated_choice_reads_the_store_and_refuses_when_unfitted(tmp_path):
    assert plantver.fit_from_calibration(plantver.NOMINAL, tmp_path / "none.json") is None
    try:
        plantver.fit_from_calibration(plantver.CALIBRATED, tmp_path / "none.json")
    except ValueError as e:
        assert "no fitted servo" in str(e)
    else:
        raise AssertionError("a calibrated plant without a servo fit must be refused")
    path = tmp_path / "cal.json"
    f = CalFile(path, "sim")
    for s in STEPS[: STEPS.index("servo") + 1]:
        sec = {"servo": {"kp": 100.0, "kv": 2.0, "td": 0.004, "j0": 3e-5}} if s == "servo" else {}
        f.record(s, Outcome(sections=sec), "sim")
    fit = plantver.fit_from_calibration(plantver.CALIBRATED, path)
    assert fit is not None and fit["servo"] == {"kp": 100.0, "kv": 2.0, "td": 0.004} and fit["j0"] == 3e-5 and fit["rev"] >= 1
