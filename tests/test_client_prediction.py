"""`routines compile`'s `predicted` as the command line says it (host/client/prediction.py)."""

import io
import urllib.error
from email.message import Message

from host.client import prediction

GOT = {"track_mm": {"max": 0.9}, "segments": [{"n": 1, "track_mm_max": 0.4}, {"n": 2, "track_mm_max": 0.9}]}


def test_a_tolerance_is_said_to_hold_or_the_segments_over_it_are_named():
    assert "holds" not in prediction.verdict(GOT, None)
    assert prediction.verdict(GOT, 1.0)["holds"] is True
    over = prediction.verdict(GOT, 0.5)
    assert (over["holds"], over["over"], over["tol_mm"]) == (False, [2], 0.5) and "lengthen" in over["note"]


def test_a_hub_that_runs_no_simulation_says_where_to_ask(monkeypatch):
    def none(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", Message(), io.BytesIO(b"404: Not Found"))

    monkeypatch.setattr(prediction.urllib.request, "urlopen", none)
    got = prediction.predicted("http://hub/", "waypoints", {}, 0.7, 1.0)
    assert "--hub sim" in got["why"]
