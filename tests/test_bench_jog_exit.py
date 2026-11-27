"""bench/jog_http.py serve(): SIGTERM / SIGHUP / a normal return end the served console the way the page's Stop ends a motion (rig.stop_all),
and the bridge and the HTTP port are let go even when the stop raises. Fakes only: no serial port, no socket beyond the test's own."""

import json
import os
import signal
import time
from types import SimpleNamespace

import pytest

from bench import jog_http
from bench.lab_record import Recording


class FakeBridge:
    closed = False

    def close(self):
        self.closed = True


class FakeRig:
    def __init__(self, stop_error=None):
        self.stops, self.br, self.stop_error = 0, FakeBridge(), stop_error

    def stop_all(self):
        self.stops += 1
        if self.stop_error is not None:
            raise self.stop_error
        return "stop sent to [1] (not confirmed)"


class FakeServer:
    closed = False

    def __init__(self, signum=None):
        self.signum = signum

    def serve_forever(self):
        if self.signum is None:
            return
        os.kill(os.getpid(), self.signum)  # the process is told to end while it serves
        time.sleep(5)  # (the handler raises at once; reaching the end means it was not installed)

    def server_close(self):
        self.closed = True


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_a_signal_stops_all_drives_releases_the_port_and_exits_with_the_signal(signum):
    rig, srv = FakeRig(), FakeServer(signum)
    with pytest.raises(SystemExit) as e:
        jog_http.serve(rig, srv)
    assert e.value.code == 128 + signum
    assert rig.stops == 1 and srv.closed and rig.br.closed


def test_a_normal_return_also_stops_and_releases():
    rig, srv = FakeRig(), FakeServer()
    jog_http.serve(rig, srv)
    assert rig.stops == 1 and srv.closed and rig.br.closed


def test_a_failing_stop_is_reported_and_the_port_is_still_released(capsys):
    rig, srv = FakeRig(stop_error=OSError("port gone")), FakeServer(signal.SIGTERM)
    with pytest.raises(SystemExit):
        jog_http.serve(rig, srv)
    assert srv.closed and rig.br.closed
    assert "stop failed: OSError: port gone" in capsys.readouterr().err


def test_the_handlers_are_put_back_after_serving():
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    jog_http.serve(FakeRig(), FakeServer())
    assert {s: signal.getsignal(s) for s in before} == before


def test_a_recording_manifest_carries_the_git_provenance(tmp_path):
    rec = Recording({"kind": "test"}, root=tmp_path)
    rec.finish(SimpleNamespace(frames=[], sends=[], timeouts=0, errors=0), "done")
    man = json.loads((rec.path / "manifest.json").read_text())
    assert "git" in man and (man["git"] is None or isinstance(man["git"], str))
