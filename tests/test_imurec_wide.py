"""host/analysis/imurec.py --wide: every pose axis is swept in each of the three bands (space: large and slow; time: up to fast and small) and
all at once in three noise bands; a routine the hub refuses is asked again at a smaller amp (nothing moved), anything else is not asked again."""

from typing import Any, cast

import numpy as np
import pytest

from host.analysis import imurec as IR


def test_each_axis_is_swept_in_every_band_and_all_axes_together():
    todo = IR.wide_motions()
    chirps = [p for s, p in todo if s == "chirp"]
    assert len(chirps) == 6 * len(IR.BANDS)
    for f0, f1, _, peak in IR.BANDS:
        band = [p for p in chirps if (p["f0"], p["f1"]) == (f0, f1)]
        axes = [int(np.flatnonzero(p["amp"])[0]) for p in band]
        assert sorted(axes) == list(range(6)) and all(np.count_nonzero(p["amp"]) == 1 for p in band)
        assert all(np.isclose(p["amp"][ax], peak[ax]) for p, ax in zip(band, axes, strict=True))
    together = [p for s, p in todo if s != "chirp"]
    assert together and all(np.count_nonzero(p["amp"]) == 6 for p in together)
    assert all(p["secs"] <= 120 for _, p in todo)  # (the hub's recorder's limit)


class Refused(Exception):
    pass


class Hub:
    def __init__(self, refuse: int, err: type[Exception] = Refused):
        self.refuse, self.err, self.asked = refuse, err, []

    def save_routine(self, prefix, gen, params):
        self.saved = (prefix, gen, params)
        return f"{prefix}-saved"

    def record(self, tag, script, **p):
        assert script == "routine" and p["routine"] == f"{tag}-saved"
        self.asked.append(p["amp"])
        if len(self.asked) <= self.refuse:
            raise self.err("too fast")

    def wait_for(self, pred, timeout):
        return True

    def wait_recorded(self, tag, timeout):
        return {"ended": "done"}


def test_a_refused_script_is_asked_again_smaller_until_it_runs():
    hub = Hub(refuse=2)
    ran, rec = IR.run_motion(
        hub, "t", "chirp", {"amp": [10.0, 0, 0, 0, 0, 0], "f0": 0.2, "f1": 3.0, "secs": 30.0}, log=lambda s: None
    )
    assert rec["ended"] == "done" and hub.asked == pytest.approx(
        [1.0, 0.7, 0.49]
    )  # (the same saved routine, at a smaller amp each time)
    assert ran["amp_run"] == pytest.approx(0.49) and ran["routine"] == "t-saved" and hub.saved[1] == "sweep"


def test_refused_every_time_or_any_other_error_is_raised():
    with pytest.raises(Refused):
        IR.run_motion(
            Hub(refuse=99), "t", "chirp", {"amp": [10.0] * 6, "f0": 0.2, "f1": 3.0, "secs": 30.0}, log=lambda s: None
        )
    hub = Hub(refuse=1, err=TimeoutError)
    with pytest.raises(TimeoutError):
        IR.run_motion(hub, "t", "chirp", {"amp": [10.0] * 6, "f0": 0.2, "f1": 3.0, "secs": 30.0}, log=lambda s: None)
    assert len(hub.asked) == 1


def test_a_recording_reaches_camd_with_its_name_mode_and_seconds(monkeypatch):
    """Through the hub (#1212): imurec.camd asks the hub (`camd record`), the hub posts camd
    (host/calrun/camdctl.py camd_control; camd's HTTP face reads only the query), and camd's own
    refusal comes back (#380). A hub refusal is {ok: False, msg}, never raised into the campaign."""
    import threading
    from http.server import ThreadingHTTPServer

    from host.base.refused import Refused
    from host.calrun import camdctl
    from host.camera import camproxy
    from vision import camd_http
    from vision.camd_core import BadRequest

    class Fake:
        dead, asked = None, []

        def record(self, name, mode, seconds):
            if not name:
                raise BadRequest("name: 1 to 40 of a-z 0-9 _ -")
            self.asked.append((name, mode, seconds))
            return {"ok": True}

        def stop(self, mode=None):
            return {"ok": True, "stopped": True}

    class HubClient:
        """The hub's camd verb handler, as the hub runs it (camdctl.camd_control)."""

        def ask(self, msg):
            kw = {k: v for k, v in msg.items() if k not in ("type", "action")}
            return camdctl.camd_control(msg["action"], **kw)

    fake = Fake()
    server = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(cast(Any, fake), threading.Semaphore(2)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{server.server_address[1]}")
    try:
        c = HubClient()
        assert IR.camd(c, "record", name="imu-follow-1205-0", mode="plate", seconds=210.0) == {"ok": True}
        assert fake.asked == [("imu-follow-1205-0", "plate", 210.0)]
        assert IR.camd(c, "stop") == {"ok": True, "stopped": True}
        assert IR.camd(c, "record", mode="plate") == {
            "ok": False,
            "msg": "HTTP 400: name: 1 to 40 of a-z 0-9 _ -",
        }

        class Refusing:
            def ask(self, msg):
                raise Refused("the lease is another page's")

        assert IR.camd(Refusing(), "record", name="x", mode="plate") == {
            "ok": False,
            "msg": "the lease is another page's",
        }
    finally:
        server.shutdown()
