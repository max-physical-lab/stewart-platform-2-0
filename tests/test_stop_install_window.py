"""Round 11 #135: a stopScript that lands in a drive's check-to-install window (inside the runner's lock, after drive's epoch check and before
its install) must hold the installed mode. realscripts.stop reads the host's mode under the runner's lock, so it runs after the install and
holds it; it never answers ok while a script the Stop did not stop is running. The Stop runs through `run_stop`: its `freeze_trim` is
acknowledged by the daemon (the runner's rpc double) and mirrored into the host's freeze cell, which is what the last assertion reads."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np

from host.safety import certify
from host.session.host import FreezeCell, Hold
from host.served.realstops import StopQueue
from tests.livestub import double_live, runner_stub, session_stub
from tests.machinestub import MachineStub


def test_a_stop_in_a_drives_install_window_holds_the_installed_mode(monkeypatch):
    from host.served import realhold

    monkeypatch.setattr(
        realhold.runfiles, "save_soon", lambda *a, **k: None
    )  # the recording's save is not what this test is about
    runner = runner_stub(lock=threading.RLock())
    host = SimpleNamespace(
        ticks=(), mode=Hold(np.zeros(6)), setpoint=np.zeros(6), trim_frozen=False, trim=None, freeze=FreezeCell()
    )
    runner.host = host
    runner.machine.client = SimpleNamespace(connected=True, rpc=lambda cmd, timeout_s=None: "trim frozen")
    session = session_stub(runner=runner, host=host, machine=MachineStub())
    live = double_live(lambda m: None, session=session)
    live.consistency.look("camera", True)
    live.vision = None
    live.session = session
    live.planning = certify.Watch(
        certify.Work(live.stops), {"kind": "script"}
    )  # the start's Watch (set until its drive returns)
    live.stops.queue = StopQueue(
        run=live.stops.run_stop, answer=lambda p, m, why: None, start=lambda fn: None
    )  # the Stop runs on the test's thread below
    result: dict = {}
    stop_thread: list[threading.Thread] = []

    class Recording:  # attach runs inside drive's locked section, after its check and before its install
        def attach(self, h, machine, _runner, camera=None, *, ball=None):
            live.stops.admit(
                "stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset()
            )  # admitted now (the admission lock only)

            def stop_run():
                out = live.stops.run_stop({"type": "stopScript"})
                result["stop"] = "ok" if out is None else f"refused: {out}"

            t = threading.Thread(target=stop_run)
            stop_thread.append(t)
            t.start()  # not joined here: the Stop waits for the runner's lock, which drive holds until the install

        def detach(self):  # the install window's recording is detached by the Stop's hold
            pass

    script_mode = SimpleNamespace(label="script")
    live.drive(page=1, mode=script_mode, recording=Recording())
    stop_thread[0].join(5)
    assert not stop_thread[0].is_alive(), "the Stop never finished"
    assert result.get("stop") == "ok"
    assert host.mode is not script_mode, "a Stop answered ok while the script it saw installed still runs"
    assert isinstance(host.mode, Hold)
    assert host.freeze.value, "run_stop's freeze_trim was not acknowledged and mirrored by the daemon"
    assert live.stops.tokens == 0
