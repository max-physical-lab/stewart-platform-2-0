"""`routines compile`'s `predicted` as the command line says it (host/client/prediction.py)."""

import io
import urllib.error
from email.message import Message

import pytest

from host.client import prediction

GOT = {"track_mm": {"max": 0.9}, "segments": [{"n": 1, "track_mm_max": 0.4}, {"n": 2, "track_mm_max": 0.9}]}


def test_a_tolerance_is_said_to_hold_or_the_segments_over_it_are_named():
    assert "holds" not in prediction.verdict(GOT, None)
    assert prediction.verdict(GOT, 1.2)["holds"] is True
    assert prediction.verdict(GOT, 1.0)["holds"] is False  # (0.9 predicted is under 1.0, but a recording may read 0.9 x margin)
    over = prediction.verdict(GOT, 0.5)
    assert (over["holds"], over["over"], over["tol_mm"]) == (False, [2], 0.5) and "lengthen" in over["note"]


@pytest.mark.parametrize(("predicted", "recorded"), [(0.946, 1.146), (0.826, 0.901)])  # the two tour routines predicted low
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
