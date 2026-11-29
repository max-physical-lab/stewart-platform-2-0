"""Exercise the bench oscillator without a powered drive."""
import math
import json
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from bench.jog_http import handler
from bench.lab_trajectory import reference
from bench.oscillation import Oscillation
from tests.oscfakes import Rig, wait_stopped


def test_reference_derivatives():
    cfg = {"center": 5, "amplitude": 2, "omega": 1, "duration": 10, "profile": "sine"}
    angle, speed, accel = reference(math.pi / 2, cfg)
    assert math.isclose(angle, 7)
    assert math.isclose(speed, 0, abs_tol=1e-10)
    assert math.isclose(accel, -2)


def test_live_snapshot_bounds_target_payload_without_changing_recorded_targets():
    osc = Oscillation(Rig())
    osc.targets.extend({"t": i / 1000, "angle": i} for i in range(4000))
    targets = osc.snapshot()["targets"]
    assert len(targets) <= 501
    assert targets[0]["angle"] == 0 and targets[-1]["angle"] == 3999
    assert len(osc.targets) == 4000


def test_run_records_feedback_then_brakes_at_duration():
    rig = Rig()
    osc = Oscillation(rig)
    assert 'started' in osc.start(3, 1, 1, 0.35)
    wait_stopped(osc)
    state = osc.snapshot()
    assert state['status'] == 'completed'
    assert len(rig.br.pushed) >= 2 and rig.br.went and rig.br.ended and rig.br.stopped
    assert rig.brakes == 1 and not rig.synced[3]
    assert state['samples'][0]['angle'] == 0
    assert state['samples'][0]['speed'] is None
    assert state['samples'][0]['drive_speed'] is None  # 0x32 is no longer read: the drive's reported speed repeats while the position moves
    assert state['samples'][0]['accel'] is None


def test_feedback_failure_stops():
    rig = Rig(feedback=False)
    osc = Oscillation(rig)
    assert 'started' in osc.start(3, 1, 1, 2)
    wait_stopped(osc)
    assert osc.snapshot()['status'] == 'feedback lost'
    assert all(s['angle'] is None for s in osc.snapshot()['samples'])
    assert rig.brakes == 1


def test_cancel_prevents_further_targets():
    rig = Rig()
    osc = Oscillation(rig)
    assert 'started' in osc.start(3, 1, 1, 3)
    time.sleep(0.12)
    osc.stop()
    wait_stopped(osc)
    count = len(rig.br.pushed)
    time.sleep(0.12)
    assert len(rig.br.pushed) == count and rig.br.stopped
    assert rig.brakes == 1


def test_no_software_motor_speed_or_angular_frequency_cap():
    rig = Rig()
    osc = rig.osc
    assert 'started' in osc.start(3, 180, 40, 0.15)
    wait_stopped(osc)
    assert rig.br.pushed and rig.br.armed is not None
    assert rig.br.armed[2] == 3000 and rig.br.armed[1] == 40000


def test_drive_disabled_during_oscillation_stops():
    rig = Rig()
    rig.drive.enabled_feedback = False
    osc = Oscillation(rig)
    assert 'started' in osc.start(3, 1, 1, 3)
    wait_stopped(osc)
    assert osc.snapshot()['status'] == 'drive not enabled or state unavailable'
    assert rig.brakes == 1


JSON = {'Content-Type': 'application/json'}


def test_http_start_and_stop_with_fake_drive():
    rig = Rig()
    rig.osc = Oscillation(rig)
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler(rig))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = HTTPConnection('127.0.0.1', server.server_port, timeout=2)
        conn.request('POST', '/api/cmd', json.dumps({'op': 'command_hz', 'arg': 25}))  # no Content-Type: a form-like POST
        assert conn.getresponse().status == 403  # bench/jog_guard.py
        conn.request('POST', '/api/cmd', json.dumps({'op': 'command_hz', 'arg': 25}), JSON)
        assert '25 Hz' in json.loads(conn.getresponse().read())['msg']
        conn.request('POST', '/api/cmd', json.dumps({'op': 'osc_start', 'id': 3, 'amplitude': 1, 'omega': 1, 'duration': 2}), JSON)
        assert 'started' in json.loads(conn.getresponse().read())['msg']
        conn.request('GET', '/api/state')
        state = json.loads(conn.getresponse().read())
        assert state['osc']['active'] and state['command_hz'] == 25
        assert state['osc']['config']['hz'] == 25
        conn.request('POST', '/api/cmd', json.dumps({'op': 'command_hz', 'arg': 30}), JSON)
        assert 'stop oscillation' in json.loads(conn.getresponse().read())['msg']
        assert rig.command_hz == 25
        conn.request('POST', '/api/cmd', json.dumps({'op': 'osc_stop'}), JSON)
        assert 'stop sent' in json.loads(conn.getresponse().read())['msg']
        wait_stopped(rig.osc)
        assert rig.brakes >= 1
        conn.close()
    finally:
        rig.osc.stop()
        server.shutdown()
        server.server_close()
        thread.join()


def test_command_rate_is_validated_and_shared():
    rig = Rig()
    assert 'invalid' in rig.set_command_hz(float('nan'))
    assert 'invalid' in rig.set_command_hz(0)
    assert 'warning' in rig.set_command_hz(5001)
    assert 'invalid' not in rig.set_command_hz(19)
    assert '879 Hz' in rig.set_command_hz(879)
    assert '25 Hz' in rig.set_command_hz(25)
    assert 'started' in rig.osc.start(3, 1, 1, 0.3)
    assert rig.osc.snapshot()['config']['hz'] == 25
    assert 'stop oscillation' in rig.set_command_hz(30)
    wait_stopped(rig.osc)
    assert rig.command_hz == 25


def test_stop_during_preparation_never_sends_motion():
    rig = Rig()
    entered, release = threading.Event(), threading.Event()

    def enabled():
        entered.set()
        release.wait(2)
        return 1

    rig.drive.enabled = enabled
    result = []
    starter = threading.Thread(target=lambda: result.append(rig.osc.start(3, 1, 1, 1)))
    starter.start()
    assert entered.wait(1)
    stopper = threading.Thread(target=rig.stop_all)
    stopper.start()
    deadline = time.monotonic() + 1
    while rig.lab.snapshot()['state'] != 'stopping' and time.monotonic() < deadline:
        time.sleep(0.005)
    assert rig.lab.snapshot()['state'] == 'stopping'
    release.set()
    starter.join(2)
    stopper.join(2)
    assert result == ['stopped']
    assert not rig.br.pushed
    assert rig.lab.snapshot()['state'] == 'idle'
