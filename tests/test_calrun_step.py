"""calrun STEP.run: a bring-up step's analysis as a job; validate is the sim-vs-real gate and its verdict goes into the
calibration store's validate section (actor calrun:validate, no host key)."""

import pytest

from host.calrun import caljobs
from host.link import calmodel
from host.contract import verbs
from host.cal.calrules import ACTOR_KEYS
from host.cal.calstore import CalStore
from tests.test_calstore import GOOD
from tests.calfixtures import seed_cal


def test_only_validate_runs_and_it_writes_the_store(tmp_path):
    argv = caljobs.step_argv("validate", str(tmp_path / "dossier"))
    assert argv[argv.index("ident.validate") - 1] == "-m" and "--store" in argv and "--real" in argv
    with pytest.raises(ValueError, match="one of validate"):
        caljobs.step_argv("servo", str(tmp_path))


def test_the_verb_is_in_the_table_with_its_steps():
    v = verbs.find({"type": "calrun", "action": "step.run", "step": "validate", "name": "d1"})
    assert v is not None


def test_the_validate_verdict_is_a_section_only_of_its_actor(tmp_path):
    assert ACTOR_KEYS["calrun:validate"] == frozenset({"validate"})
    path = tmp_path / "c.json"
    seed_cal(calmodel.validate(GOOD), path)  # a whole calibration (the validate runs after the bring-up, on one)
    store = CalStore(path, fullsync=False)
    store.update("calrun:validate", "validate: PASS", lambda d: d.__setitem__("validate", {"ok": True}))
    assert store.read()["validate"] == {"ok": True}
    with pytest.raises(ValueError, match="may not change"):
        store.update("calrun:validate", "bad", lambda d: d.__setitem__("zero", [0.0] * 6))  # a host key: refused
