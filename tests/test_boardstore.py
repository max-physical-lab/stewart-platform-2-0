"""host/cal/boardstore.py: the vision fit's sections, the basis, the twin gate, and the store's actor rules for the four vision writers.
Pure: no camera, no rig; the store is a tmp file (CalStore, fullsync off)."""

import numpy as np
import pytest

from host.cal.calstore import CalStore
from host.cal import boardstore as BS
from vision.intrinsics import LENS_GOOD, Intrinsics

K = np.array([[650.0, 0, 640.0], [0, 650.0, 480.0], [0, 0, 1]])


def lens(rms: float) -> Intrinsics:
    return Intrinsics(K, np.zeros(5), (1280, 960), rms, 40, True)


def test_a_lens_is_good_iff_its_rms_is_at_most_the_threshold():
    assert LENS_GOOD == 0.3
    assert BS.lens_section(lens(0.3), "lens1", "t")["quality"] == "good"
    assert BS.lens_section(lens(0.31), "lens1", "t")["quality"] == "warn"


def test_the_lens_sha_covers_the_fit_not_the_bookkeeping():
    a = BS.lens_sha(lens(0.2))
    assert a == BS.lens_sha(lens(0.9))  # the rms is the fit's report, not part of its identity
    assert a != BS.lens_sha(Intrinsics(K * 1.001, np.zeros(5), (1280, 960), 0.2, 40, True))


def test_the_basis_is_the_rev_and_the_host_keys_it_depends_on():
    assert BS.basis_of({"rev": 12, "turns": [1, 0, 0, 0, 0, 0], "zero": [0.5] * 6, "lens": {}}) == {
        "rev": 12,
        "turns": [1, 0, 0, 0, 0, 0],
        "zero": [0.5] * 6,
    }
    assert BS.basis_of({}) == {"rev": 0, "turns": [], "zero": []}


def test_a_board_yawed_past_five_degrees_is_the_twin_case():
    assert BS.twin_suspect(-120.4) and not BS.twin_suspect(3.0) and not BS.twin_suspect(-5.0)


def test_selfcal_sections_flag_the_twin_and_carry_the_basis():
    p = np.zeros(16)
    p[8] = -120.0
    sd = np.full(16, 0.1)
    sc, prop = BS.selfcal_sections(
        p,
        sd,
        0.5,
        [0.4, 0.6],
        2,
        ["plate1"],
        np.zeros(6),
        np.full(6, 0.01),
        "lensSHA",
        "rigSHA",
        {"rev": 7, "turns": [0] * 6, "zero": [0] * 6},
        0.5,
        "t",
    )
    assert sc["twin_suspect"] and prop["twin_suspect"] and prop["from_rev"] == 7 and prop["applied_rev"] is None
    assert set(sc["params"]) == set(BS.PARAMS) and sc["noise_label"].startswith("corner noise")


def test_the_vision_writers_change_only_their_own_sections(tmp_path):
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    sec = BS.lens_section(lens(0.2), "lens1", "t")
    store.update(BS.ACTOR["lens"], "lens", lambda d: BS.set_lens(d, sec, {"status": "done"}), create=True)
    assert store.read()["lens"]["quality"] == "good" and store.rev() == 1
    with pytest.raises(ValueError, match="may not change"):  # the lens writer may not touch a host key
        store.update(BS.ACTOR["lens"], "steal zero", lambda d: d.__setitem__("zero", [1.0] * 6))
    assert store.rev() == 1  # and nothing was written


def test_set_selfcal_marks_an_older_model_stale_through_the_store(tmp_path):
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    store.update(
        BS.ACTOR["model"],
        "model",
        lambda d: BS.set_model(d, {"cam": [0] * 6, "stale": None}, {"status": "done"}),
        create=True,
    )
    sc, prop = BS.selfcal_sections(
        np.zeros(16),
        np.ones(16),
        0.4,
        [0.4],
        1,
        ["r"],
        np.zeros(6),
        np.ones(6),
        "l",
        "r",
        {"rev": 1, "turns": [], "zero": []},
        0.4,
        "t",
    )
    store.update(
        BS.ACTOR["selfcal"], "selfcal", lambda d: BS.set_selfcal(d, sc, prop, {"square": 19.5}, {"status": "done"})
    )
    doc = store.read()
    assert doc["board"]["model"]["stale"] == "selfcal@rev 2" and doc["steps"]["board"]["status"] == "done"
