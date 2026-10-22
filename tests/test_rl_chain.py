"""The physical-alignment chain: a sysid refit → rl.fit → the law accepted, a stale actor and a changed input refused."""

import json

import pytest

from balance.servo import load as servo_load
from rl import fit
from rl import law as L
from rl.policy import Actor


def test_refit_machine_chain(tmp_path):
    p, fixed = servo_load()
    refit = {"servo": {"kp": p["kp"] * 1.1, "td": p["td"] + 2e-4}, "j0": fixed["j0"] * 1.05}  # ident/sim.py World's shape
    (tmp_path / "refit.json").write_text(json.dumps(refit))
    out = tmp_path / "law.json"
    fit.main(["--seeds", "1", "--duration", "0.5", "--servo", str(tmp_path / "refit.json"), "-o", str(out)])
    law = L.load(out)  # accepted: stamped with the refit it was fitted on
    fs = {"seeds": 1, "duration": 0.5}
    assert law["machine"] == refit and law["inputs"] == L.inputs(refit, "golf", fit=fs)
    assert law["inputs"] != L.inputs(None, "golf", fit=fs)  # the stock machine's stamp is another
    assert law["inputs"] != L.inputs(refit, "golf", fit={**fs, "seeds": 2})  # another fit's settings too
    Actor([], law=law["inputs"]).check(law)
    with pytest.raises(RuntimeError, match="retrain"):
        Actor([], law="stale").check(law)  # trained on another law
    with pytest.raises(RuntimeError, match="region"):
        Actor([], law=law["inputs"], box=[1.0] * 6).check(law)  # trained in another shield region
    changed = {**law, "machine": {**refit, "j0": refit["j0"] * 1.01}}  # the machine moved since the fit
    out.write_text(json.dumps(changed))
    with pytest.raises(RuntimeError, match="rl.fit"):
        L.load(out)
    out.write_text(json.dumps({**law, "excite": [1.0] * 6}))  # fitted under another region's excitation
    with pytest.raises(RuntimeError, match="excitation"):
        L.load(out)
    out.write_text(json.dumps({**law, "box": [1.0] * 6}))  # only the shield's box moved (a SHRINK change): the law holds
    assert L.load(out)["box"] == [1.0] * 6
