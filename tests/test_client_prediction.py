"""`routines compile`'s `predicted` as the command line says it (host/client/prediction.py)."""

import io
import urllib.error
from email.message import Message
from types import SimpleNamespace

import pytest

from host.client import asks, prediction
from host.routines import model
from host.routines.generators import waypoints

GOT = {"track_mm": {"max": 0.9}, "segments": [{"n": 1, "track_mm_max": 0.4}, {"n": 2, "track_mm_max": 0.9}]}


def test_a_tolerance_is_said_to_hold_or_the_segments_over_it_are_named():
    assert "holds" not in prediction.verdict(GOT, None)
    assert prediction.verdict(GOT, 1.2)["holds"] is True
    assert (
        prediction.verdict(GOT, 1.0)["holds"] is False
    )  # (0.9 predicted is under 1.0, but a recording may read 0.9 x margin)
    over = prediction.verdict(GOT, 0.5)
    assert (over["holds"], over["over"], over["tol_mm"]) == (False, [2], 0.5) and "lengthen" in over["note"]


def test_the_real_hubs_allowance_is_added_and_a_slower_move_is_not_advised_under_it():
    got = {**GOT, "allow_mm": 0.26}
    assert prediction.verdict(got, 1.17)["holds"] is True and "margin" not in prediction.verdict(got, 1.17)
    over = prediction.verdict(got, 1.0)  # (0.9 + 0.26 is over; segment 1 with it is under)
    assert (over["holds"], over["over"]) == (False, [2]) and "tol_mm - allow_mm" in over["note"]
    for tol in (0.2, 0.26):  # (#1101: at or under the allowance no routine could pass, so it is no verdict on this one)
        out = prediction.verdict(got, tol)
        assert out["holds"] is None and "over" not in out and "cannot be judged" in out["note"]


@pytest.mark.parametrize(
    ("predicted", "recorded"), [(0.946, 1.146), (0.826, 0.901)]
)  # the two tour routines predicted low
def test_holds_is_not_said_of_a_tolerance_the_recording_of_a_routine_missed(predicted, recorded):
    got = {"track_mm": {"max": predicted}, "segments": [{"n": 1, "track_mm_max": predicted}]}
    assert prediction.verdict(got, recorded - 0.001)["holds"] is False


def test_a_long_routine_is_waited_for_by_its_length_and_a_timeout_says_the_limit(monkeypatch, capsys):
    waits = []

    def slow(_req, timeout):
        waits.append(timeout)
        raise TimeoutError("timed out")

    monkeypatch.setattr(prediction.urllib.request, "urlopen", slow)
    got = prediction.predicted("http://hub/", "waypoints", {}, 0.4, 30.0, 150.0)
    assert waits == [450.0] and "150 s routine" in capsys.readouterr().err
    assert "450 s" in got["why"] and "--timeout" in got["why"] and "fewer" in got["why"]


def test_a_hub_that_runs_no_simulation_says_where_to_ask(monkeypatch):
    def none(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", Message(), io.BytesIO(b"404: Not Found"))

    monkeypatch.setattr(prediction.urllib.request, "urlopen", none)
    got = prediction.predicted("http://hub/", "waypoints", {}, 0.7, 1.0)
    assert "--hub sim" in got["why"]


def test_a_routine_too_long_to_predict_is_answered_at_once_with_how_long_it_would_take(monkeypatch):
    asked: list = []
    monkeypatch.setattr(prediction, "predicted", lambda *a: asked.append(a) or {"track_mm": {"max": 0.1}})
    compiled = {"check": {"bad": None}, "duration": 500.0}
    msg = {"gen": "brown", "params": {}}
    got = prediction.of_compile(SimpleNamespace(url="http://hub"), msg, compiled, 0.5, 250.0, 30.0)
    assert not asked and got is not None and "750 s" in got["why"] and "--timeout 750" in got["why"]
    assert prediction.of_compile(SimpleNamespace(url="http://hub"), msg, compiled, 0.5, 800.0, 800.0) == {
        "track_mm": {"max": 0.1}
    }


def test_the_help_gives_no_error_formula_and_the_margin_says_where_it_was_measured():
    assert (
        "1.875" not in waypoints.NOTE and "`predicted`" in waypoints.NOTE
    )  # (the peak speed was read as the error in mm, #1140)
    assert all(x in prediction.JUDGED for x in (f"{prediction.MARGIN:g}", "1.146", "0.946"))


def test_the_compile_note_says_peak_has_no_sign():
    down = model.from_offsets([[0.0] * 6, [0.0, 0.0, -1.5, 0.0, 0.0, 0.0]], 10_000)
    assert (
        down.peak()[2] == 1.5 and "without sign" in asks.COMPILED_NOTE and "offset from home" not in asks.COMPILED_NOTE
    )  # (#1142: z -1.5 read as +1.5)
