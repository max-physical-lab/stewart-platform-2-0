"""kin/crank.py and kin/lash.py against the shared golden (tests/fixtures/crank_lash_golden.json), which
rtcore/crates/sp2-core/tests/crank_lash_golden.rs drives through the Rust CrankIK/LashIK: one fixture,
both implementations, the tolerances stated in the fixture itself. The golden's legs are the Python
CrankIK's derived geometry over the built rig, its cases a pose grid (zero, home, tilt/yaw/z
extremes, combined, a load-reversal pose, one unreachable) with each side's reach, Jacobian, static
load, backlash offset, encoder angles and both forwards. Regenerate (Python side only):
`uv run python -m tests.test_crank_lash_golden` rewrites the fixture."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from kin import lash as LA
from kin.crank import CrankIK

GOLDEN = Path(__file__).parent / "fixtures" / "crank_lash_golden.json"
BETA = np.radians([1.0, 2.0, 0.5, 1.5, 0.8, 2.2])  # rad per leg: the fixture's lash beta
GUESS = [0, 0, 40, 0, 0, 0]  # mm, deg: both forwards start here (the fixture stores it per case)


def _golden() -> dict:
    return json.loads(GOLDEN.read_text())


try:
    _CASES = _golden()["cases"]
except FileNotFoundError:  # the regen entry below must run before the fixture exists
    _CASES = []


def test_the_golden_exists():
    assert GOLDEN.is_file(), (
        "tests/fixtures/crank_lash_golden.json missing: uv run python -m tests.test_crank_lash_golden"
    )


def _lik(rig: dict) -> LA.LashIK:
    return LA.LashIK(CrankIK(rig), BETA)


def test_the_constants_are_the_golden_ones():
    c = _golden()["constants"]
    assert (LA.BAND, LA.FK_PASSES, LA.FK_TOL) == (c["BAND"], c["FK_PASSES"], c["FK_TOL"])


def test_the_legs_are_the_golden_ones(rig_json):
    g, ik = _golden(), CrankIK(rig_json)
    assert np.allclose(ik.center, g["center"], atol=1e-12)
    assert [int(b) for b in ik.branch] == g["branch"]
    for i, leg in enumerate(g["legs"]):
        for key, got in (
            ("upper", ik.upper[i]),
            ("pivot", ik.pivot[i]),
            ("e1", ik.e1[i]),
            ("e2", ik.e2[i]),
            ("w", ik.w[i]),
        ):
            assert np.allclose(got, leg[key], atol=1e-12), f"leg {i} {key}"
        assert np.allclose([ik.c[i], ik.rod[i]], [leg["c"], leg["rod"]], atol=1e-12), f"leg {i} c/rod"
    assert np.allclose(BETA, g["beta_rad"], atol=0)


@pytest.mark.parametrize("case", _CASES, ids=lambda c: c["name"])
def test_reach_jacobian_and_load_match_the_golden(case, rig_json):
    tol, ik = _golden()["tolerances"], CrankIK(rig_json)
    pose, (q, ok) = np.array(case["pose"], float), ik.reach(case["pose"])
    assert [bool(b) for b in ok] == case["ok"], case["name"]
    for i, want in enumerate(case["q"]):
        if want is not None:
            assert abs(q[i] - want) <= tol["q_rad"], f"{case['name']} leg {i} q"
    if case["jacobian"] is not None:
        assert np.abs(ik.jacobian(pose) - np.array(case["jacobian"])).max() <= tol["jacobian"], case["name"]
        assert np.abs(LA.load(ik, pose) - np.array(case["load"])).max() <= tol["load"], case["name"]


@pytest.mark.parametrize("case", _CASES, ids=lambda c: c["name"])
def test_lash_and_the_forwards_match_the_golden(case, rig_json):
    tol, lik = _golden()["tolerances"], _lik(rig_json)
    pose = np.array(case["pose"], float)
    if case["lash_offset"] is not None:
        assert np.abs(lik.offset(pose) - np.array(case["lash_offset"])).max() <= tol["q_rad"], case["name"]
        assert np.abs(lik.reach(pose)[0] - np.array(case["encoder"])).max() <= tol["q_rad"], case["name"]
    if case["forward"] is not None:
        q = np.array([np.nan if v is None else v for v in case["q"]], float)
        got = lik.geo.forward(q, guess=np.array(case["guess"], float))
        assert np.abs(got - np.array(case["forward"])).max() <= tol["pose"], case["name"]
        got = lik.forward(np.array(case["encoder"], float), guess=np.array(case["guess"], float))
        assert np.abs(got - np.array(case["lash_forward"])).max() <= tol["pose"], case["name"]


POSES = [
    ("zero", [0, 0, 0, 0, 0, 0]),
    ("home_z40", [0, 0, 40, 0, 0, 0]),
    ("mixed_a", [10, -15, 55, 5, -4, 12]),
    ("mixed_b", [-12, 8, 30, -6, 7, -15]),
    ("roll_plus", [0, 0, 35, 25, 0, 10]),
    ("roll_minus", [0, 0, 35, -25, 0, -10]),
    ("pitch_plus", [0, 0, 35, 0, 25, 10]),
    ("pitch_minus", [0, 0, 35, 0, -25, -10]),
    ("yaw_plus", [0, 0, 40, 0, 0, 45]),
    ("yaw_minus", [0, 0, 40, 0, 0, -45]),
    ("combined_low", [15, 15, 25, 15, 15, 20]),
    ("combined_high", [-15, -15, 55, -15, -15, -20]),
    ("z_low", [0, 0, 10, 5, 5, 5]),
    ("z_high", [0, 0, 70, -5, -5, -5]),
    ("load_reversal", [36.9, 18.0, 43.3, -6.7, -10.2, 28.2]),
    ("unreachable_z", [0, 0, 150, 0, 0, 0]),
]


def _regen() -> dict:
    """The fixture from the Python side: CrankIK/LashIK over the built rig. A grid pose that does
    not reach (other than unreachable_z) or a forward that does not converge fails here, loudly."""
    from tests.built import rig_path

    rig = json.loads(rig_path().read_text())
    ik, lik = CrankIK(rig), _lik(rig)
    cases = []
    for name, pose in POSES:
        p = np.array(pose, float)
        q, ok = ik.reach(p)
        case = {
            "name": name,
            "pose": pose,
            "q": [float(q[i]) if ok[i] else None for i in range(6)],
            "ok": [bool(b) for b in ok],
            "jacobian": None,
            "load": None,
            "lash_offset": None,
            "encoder": None,
            "guess": GUESS,
            "forward": None,
            "lash_forward": None,
        }
        if name == "unreachable_z":
            assert not ok.all(), "unreachable_z reaches: pick a pose past the workspace"
        else:
            assert ok.all(), f"{name}: a leg does not reach"
            case["jacobian"] = ik.jacobian(p).tolist()
            case["load"] = LA.load(ik, p).tolist()
            case["lash_offset"] = lik.offset(p).tolist()
            case["encoder"] = lik.reach(p)[0].tolist()
            for guess in (np.array(GUESS, float), (np.array(GUESS, float) + p) / 2, p):
                try:
                    case["forward"] = ik.forward(q, guess=guess).tolist()
                    case["lash_forward"] = lik.forward(case["encoder"], guess=guess).tolist()
                except ValueError:
                    continue
                case["guess"] = guess.tolist()
                break
            else:
                raise AssertionError(f"{name}: neither forward converges from home, halfway or the pose")
        cases.append(case)
    return {
        "about": (
            "CrankIK/LashIK golden shared by kin/crank.py+kin/lash.py (tests/test_crank_lash_golden.py) and "
            "rtcore machines/stewart/core/kin/crank.rs+machines/stewart/core/kin/lash.rs (rtcore/crates/sp2-core/tests/crank_lash_golden.rs). "
            "legs/center/branch: the Python CrankIK's derived geometry over the built rig; beta_rad: "
            "tests/test_crank_lash_golden.py's BETA; cases: poses (mm, deg) -> q/ok (reach), jacobian "
            "(dq/dx, rad per mm/deg), load (static_load), lash_offset/encoder (LashIK), forward/"
            "lash_forward (FK of q/encoder from guess). Tolerances are what both implementations must "
            "meet the fixture within. Regenerate: uv run python -m tests.test_crank_lash_golden."
        ),
        "constants": {"BAND": float(LA.BAND), "FK_PASSES": int(LA.FK_PASSES), "FK_TOL": float(LA.FK_TOL)},
        "tolerances": {"q_rad": 1e-9, "pose": 1e-6, "load": 1e-6, "jacobian": 1e-9},
        "center": ik.center.tolist(),
        "legs": [
            {
                "upper": ik.upper[i].tolist(),
                "pivot": ik.pivot[i].tolist(),
                "e1": ik.e1[i].tolist(),
                "e2": ik.e2[i].tolist(),
                "w": ik.w[i].tolist(),
                "c": float(ik.c[i]),
                "rod": float(ik.rod[i]),
            }
            for i in range(ik.n)
        ],
        "branch": [int(b) for b in ik.branch],
        "beta_rad": BETA.tolist(),
        "cases": cases,
    }


if __name__ == "__main__":
    GOLDEN.write_text(json.dumps(_regen(), indent=1) + "\n")
    print(f"wrote {GOLDEN}")
