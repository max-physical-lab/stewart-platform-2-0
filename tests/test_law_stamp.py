"""returning/law.json's stamp (returning/strike.py plant_hash) moved with the tennis ball and the rally's wall
(0f7d169b) and again with the Balance cap's balance/plant.py edits (3a798974, 9eaf68d7); a restamp is justified only if
the ball–plate contact the laws were fitted on did not move. Pinned here: returning/fit.py's own impacts (oblique,
spinning, on the plate the drives hold) on today's plant against those recorded before the tennis/wall commit
(0f7d169b^: golf, ping-pong) and at it (tennis). Recorded on felix: today's equal those to the last bit; the bound
(1e-6 m/s, rad/s) leaves other platforms their last bits (docs/pitfalls.md cross-platform) and catches any change to
the contact's physics. On a pass the stamp may follow the hash; on a failure the laws are refitted (returning/fit.py)."""

import numpy as np
import pytest

from balance.plant import Plant
from returning.fit import impact

GOLDEN = {
    "golf": [
        {"vn": 1.0, "vt": 0.3, "spin": 100.0,
         "v1": [0.6382162473947642, 2.78509773554558e-08, 0.8240006202172333],
         "w1": [-5.249238900093296e-07, 60.95454972708851, -1.7248515598436115e-08]},
        {"vn": 6.0, "vt": 2.0, "spin": -100.0,
         "v1": [0.6741258038942162, 2.1945366722612247e-07, 4.8017849680676905],
         "w1": [-2.969118385842816e-06, 52.21705597590237, -1.562323807058149e-07]},
    ],
    "pingpong": [
        {"vn": 1.0, "vt": 0.3, "spin": 100.0,
         "v1": [0.7793227506851246, 3.7621558141512516e-10, 0.8948274186027306],
         "w1": [-9.812238652754524e-09, 63.211224036889085, 1.3760543718673276e-08]},
        {"vn": 6.0, "vt": 2.0, "spin": -100.0,
         "v1": [0.41765243680591335, 2.2793931559748564e-09, 5.219604511736484],
         "w1": [-5.834765023249269e-08, 20.97737086979725, -1.727659977472404e-08]},
    ],
    "tennis": [
        {"vn": 1.0, "vt": 0.3, "spin": 100.0,
         "v1": [1.2012822145177353, 1.4727894862750083e-07, 0.7763233189082417],
         "w1": [-8.47412518277039e-06, 51.15293429771607, -1.5385967801063864e-06]},
        {"vn": 6.0, "vt": 2.0, "spin": -100.0,
         "v1": [0.08665184182284462, 2.4881085789451913e-06, 4.541216852362671],
         "w1": [-4.437787238134387e-05, 3.046089089729275, -1.8040424805687943e-07]},
    ],
}


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_the_laws_contact_is_unchanged(name):
    p = Plant(name)
    p.advance(0.2)
    for g in GOLDEN[name]:
        got = impact(p, g["vn"], g["vt"], g["spin"])
        for k in ("v1", "w1"):
            np.testing.assert_allclose(got[k], g[k], rtol=0, atol=1e-6, err_msg=f"{name} {k} {g['vn'], g['vt']}")

