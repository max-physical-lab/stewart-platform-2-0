"""Probe on the emulated hub: the shutdown behind a lock that is not let go; file and network work under the tick's lock; Stops at random moments of a
trial that takes another's place."""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
import traceback

import pytest

from host import client as hc
from host.served import runbundle
from host.session.host import Hold
from tests import built
from tests.realws import emu_server, run, until
from tests.test_real_client import off_loop

try:
    from tests.test_run_replaced_emu import _leader, _trial
except ImportError:  # (the old code's tree)
    from tests.probe_emu_support import _leader, _trial

OUT = os.environ.get("OUT", "/tmp")


@pytest.fixture(autouse=True)
def _own_state(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


@pytest.mark.parametrize("wedge_s", [0.0, 12.0])
@pytest.mark.parametrize("trial", [False, True])
def test_when_the_stop_goes_out_at_a_shutdown(wedge_s, trial):
    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            s = live.session
            if trial:
                await _trial(cl, live, "one")
            real, called = s.machine.close, []

            def close(stop=True):
                called.append(time.monotonic())
                real(stop=stop)
                called.append(time.monotonic())

            s.machine.close = close
            held, free = threading.Event(), threading.Event()

            def wedge():
                with s.runner.lock:
                    held.set()
                    free.wait(wedge_s)

            if wedge_s:
                threading.Thread(target=wedge, daemon=True).start()
                held.wait(5)
            t0 = time.monotonic()
            await off_loop(live.end.shutdown)
            stops = [(round(at - t0, 2)) for at in called]
            print(f"\n== shutdown, lock held {wedge_s:g} s, trial {trial}: the machine told stop {stops[:1]} s after, let go {stops[1:]}; "
                  f"all done {time.monotonic() - t0:.2f} s")
            free.set()
            await off_loop(cl.close)

    run(go(), 600)


def test_file_and_network_work_under_the_lock():
    seen: dict = {}
    box: list = []

    def hook(event, args):
        if not box or event not in ("open", "socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.rename", "os.mkdir", "os.remove"):
            return
        if box[0]._is_owned():
            fr = [f for f in traceback.extract_stack()[:-1] if "/host/" in f.filename or "/core/" in f.filename]
            key = event + " " + str(args[0])[-60:] + " | " + " < ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}:{f.name}" for f in fr[::-1][:7])
            seen[key] = seen.get(key, 0) + 1

    sys.addaudithook(hook)

    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            box.append(live.session.runner.lock)
            await _trial(cl, live, "one")
            await _trial(cl, live, "two")
            home = live.session.ready()[0].home.tolist()
            await off_loop(cl.command, {"type": "move", "target": home, "legs": None})
            await until(lambda: isinstance(live.session.host.mode, Hold), 60)
            await _trial(cl, live, "three")
            await off_loop(live.end.shutdown)
            box.clear()
            await off_loop(cl.close)

    run(go(), 900)
    print("\n== under the runner's lock:")
    for k, n in sorted(seen.items(), key=lambda kv: -kv[1]):
        print(n, k)


def test_stops_at_random_moments_of_a_trial_that_takes_anothers_place():
    rng = random.Random(7)
    rows = []

    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            other = await off_loop(hc.Client, f"http://127.0.0.1:{c.port}")
            for k in range(14):
                a, b = f"a{k}", f"b{k}"
                await _trial(cl, live, a)
                done: list = []

                def second():
                    try:
                        cl.command({"type": "mode", "mode": "balance", "secs": 60, "record": b}, lambda: live.trials.trial is not None
                                   and live.trials.trial.record == b, 60.0)
                        done.append("accepted")
                    except Exception as e:  # noqa: BLE001
                        done.append(f"{type(e).__name__}: {e}")

                t = threading.Thread(target=second, daemon=True)
                before = live.trials.trial
                t.start()
                if k % 2:  # around the install itself
                    end = time.monotonic() + 30
                    while live.trials.trial is before and time.monotonic() < end:
                        time.sleep(0)
                    await off_loop(time.sleep, rng.random() * 0.003)
                else:
                    await off_loop(time.sleep, rng.random() * 0.8)
                at = live.trials.trial.record if live.trials.trial is not None else None
                try:
                    await off_loop(other.command, {"type": "stopScript"})
                    stop = "ok"
                except Exception as e:  # noqa: BLE001
                    stop = f"{type(e).__name__}: {e}"
                await off_loop(t.join, 70)
                for _ in range(400):
                    if isinstance(live.session.host.mode, Hold) and live.trials.trial is None and live.recs.recording is None and not live.recs.saving:
                        break
                    await off_loop(time.sleep, 0.05)
                s = live.session
                tapes = {n: runbundle.tape_file(n).exists() for n in (a, b)}
                rows.append({"k": k, "at": at, "stop": stop, "second": done, "mode": type(s.host.mode).__name__, "label": s.host.mode.label,
                             "trial": live.trials.trial and live.trials.trial.record, "rec": live.recs.recording and live.recs.recording.name,
                             "tap": s.runner.sent_log is not None, "wrapped": "tick" in s.host.__dict__, "tapes": tapes, "fatal": live.fatal})
                print("==", json.dumps(rows[-1]))
                if live.trials.trial is not None:
                    await off_loop(other.command, {"type": "stopScript"})
            await off_loop(other.close)
            await off_loop(cl.close)

    try:
        run(go(), 1500)
    finally:
        with open(f"{OUT}/storm.json", "w") as f:
            json.dump(rows, f)
