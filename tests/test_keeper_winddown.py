"""#1112 (SC8): when a REAL task's bench hold ends, the machine is wound down at once by the hub's idle park (host/served/idlepark.py), not left
holding for PARK_AFTER (600 s). A keeper-run command that ends with rc 1 and a keeper that is sent SIGTERM each end with the machine at the park pose and
its drives released, within a bound. A machine that is faulted is never released: it holds power where it stands, and `park.why_not` says why, in the hub's
frame and in the keeper's own output. A hold left to run out (the keeper killed with -9, its command with it) is the #953 fault: no wind-down, power held,
the reason in `park.why_not`.

All on the emulated machine through a hub (as tests/test_hold_hub.py); the keeper is the real process, `python -m host.client.keeper`."""

import asyncio
import json
import os
import signal
import sys
import threading

import psutil
import pytest

from host.client import keeper as keepermod
from host.served import realcmd, realmove, realpark
from host.session import holding, powerverb

from tests.realws import emu_server, enable_on, next_msg, pumping, run, until

START_S = 20.0  # wall s from the end of the bench hold to the idle park's move being under way (PARK_AFTER is 600)
PARKED_S = 150.0  # wall s the move to the park pose and the release take at most on the emulated machine (tests/test_idlepark_emu.py waits 120)
EXPIRY_S = holding.TTL_S + 25.0  # wall s a hold left alone takes to run out and the hub to see it

HOLD_WINDOW = "import time; time.sleep(600)"  # a command that holds the bench until it is stopped
BEGAN = "import os\nopen(os.environ['W1112_STARTED'], 'w').close()\n"  # what every command says first: it is running
EXIT_1 = "import sys; sys.exit(1)"


@pytest.fixture(autouse=True)
def _own_state(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_STATE_DIR", str(tmp_path)
    )  # (the hold record and the park record are files of a hub's state directory)
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)
    monkeypatch.delenv(holding.ENV, raising=False)


async def machine_on(c, hub):
    """The booted machine enabled and left alone: on, holding at home, nobody leading."""
    pumping(c)
    a = await c.ws_connect("/ws?role=agent")
    await next_msg(a, "hello", 120)
    await a.send_str(json.dumps({"type": "claim"}))
    await enable_on(a, hub.live)
    await a.close()  # (a page that closes lets the lease go)
    return hub.live


async def keeper(c, command: str, tmp_path, *opts: str):
    """`python -m host.client.keeper … -- python -c COMMAND` as its own process group: the keeper and its command, as `jobdesk real` starts them."""
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "host.client.keeper",
        "--hub",
        str(c.server.make_url("")),
        "--id",
        "w1112",
        "--who",
        "me",
        *opts,
        "--",
        sys.executable,
        "-c",
        BEGAN + command,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        env={**os.environ, "SP2_STATE_DIR": str(tmp_path), "W1112_STARTED": str(tmp_path / "started")},
    )


async def held(tmp_path):
    """The hold is taken and the command has begun (a TERM before it would leave it unstarted, and its stderr open past the keeper's end)."""
    await until(lambda: (tmp_path / holding.FILE).exists() and (tmp_path / "started").exists(), 90)


def as_it_stands(live) -> dict:
    """What says why the idle park did or did not do its work."""
    s, idle = live.session, live.idle
    return {
        "park": idle.view(s),
        "pinned": idle.pinned,
        "hold": idle.hold_id,
        "stops": live.stops.epoch,
        "mode": type(s.host.mode).__name__,
        "status": s.status(),
        "failed": s.runner.failed,
    }


async def wound_down(live):
    """The idle park's own move is under way within START_S of the hold's end, and ends with the machine at the park pose, off."""

    def parking() -> bool:
        mode = live.session.host.mode
        return live.session.status().state == "off" or (isinstance(mode, realmove.Go) and mode.park)

    await until(parking, START_S, lambda: as_it_stands(live))
    await until(lambda: live.session.status().state == "off", PARKED_S)
    assert realpark.at_park(live.session.host.measured())


@pytest.mark.usefixtures("patient_emulator")
def test_a_keeper_command_that_ends_with_rc_1_winds_the_machine_down(tmp_path):
    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            k = await keeper(c, f"import time; time.sleep(3); {EXIT_1}", tmp_path)
            await held(tmp_path)
            assert await asyncio.wait_for(k.wait(), 90) == 1
            await wound_down(live)

    run(go(), 400)


@pytest.mark.usefixtures("patient_emulator")
def test_a_keeper_sent_sigterm_winds_the_machine_down(tmp_path):
    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            k = await keeper(c, HOLD_WINDOW, tmp_path)
            await held(tmp_path)
            k.send_signal(signal.SIGTERM)
            assert await asyncio.wait_for(k.wait(), 90) == 128 + signal.SIGTERM
            await wound_down(live)

    run(go(), 400)


@pytest.mark.usefixtures("patient_emulator")
@pytest.mark.parametrize("busy", [False, True])
def test_the_keeper_says_that_it_winds_down_only_once_the_hub_has_taken_it(monkeypatch, capsys, busy):
    """Behind a command that still runs on the hub its `park --after 0` waits: the keeper does not know, says so and leaves, and the command runs."""
    began, end = threading.Event(), threading.Event()

    def long(live, page, msg) -> None:
        began.set()
        assert end.wait(120)

    monkeypatch.setitem(realcmd.REAL_HANDLERS, "fw", long)
    monkeypatch.setattr(keepermod, "ANSWER_S", 2.0)

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            try:
                if busy:
                    a = await c.ws_connect("/ws?role=agent")
                    await a.send_str(json.dumps({"type": "fw", "action": "log"}))
                    await until(began.is_set)
                    await a.close()
                    await until(lambda: hub.lease.holder is None)
                keeper = keepermod.Keeper(str(c.make_url("")), "a test", "me")
                await asyncio.to_thread(keeper.wind_down)
                await until(lambda: hub.lease.holder is None)
            finally:
                end.set()
            said = capsys.readouterr().err
            assert ("winding the machine down now" in said) == (not busy), said
            assert ("NOT KNOWN" in said) == busy, said
            await wound_down(live)

    run(go(), 400)


@pytest.mark.usefixtures("patient_emulator")
@pytest.mark.parametrize("starved", [False, True], ids=["link up", "link lost"])
def test_a_hold_left_to_run_out_stays_a_fault_that_holds_power_and_says_why(tmp_path, monkeypatch, starved):
    """kill -9 of the keeper and its command: nothing runs after it. The hold running out is a fault (#953), not an end of work: no wind-down, the drives
    stay on where they stand, and `park.why_not` says why. A daemon that got no CPU for 0.4 s on the way lost the link, and the board stopped with the
    drives on (#1964): that is then what `park.why_not` says, and the fault stands behind it."""
    released = []
    real_power = powerverb.power
    monkeypatch.setattr(powerverb, "power", lambda live, msg, *a: (released.append(msg), real_power(live, msg, *a))[1])

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            losses = lambda: len(live.session.machine.log.events("lost"))
            before = losses()
            k = await keeper(c, HOLD_WINDOW, tmp_path)
            await held(tmp_path)
            if starved:
                path = str(live.session.machine.binary.path)
                (daemon,) = [p for p in psutil.Process().children(recursive=True) if p.cmdline()[:1] == [path]]
                daemon.send_signal(signal.SIGSTOP)
                await asyncio.sleep(1.0)
                daemon.send_signal(signal.SIGCONT)
                await until(lambda: losses() > before, 30)
            released.clear()
            os.killpg(k.pid, signal.SIGKILL)
            await k.wait()
            await until(lambda: "ran out" in (live.idle.pinned or ""), EXPIRY_S, lambda: as_it_stands(live))
            await asyncio.sleep(5.0)  # (the watchdog's passes: a wind-down would have begun)
            mode, st = live.session.host.mode, live.session.status()
            assert not (isinstance(mode, realmove.Go) and mode.park), mode
            assert not [m for m in released if m.get("action") == "release"], released
            state, says = ("stopped", "stopped with the drives on") if losses() > before else ("on", "ran out")
            assert st.state == state and set(st.drives) == {"on"}, as_it_stands(live)
            assert says in live.idle.view(live.session)["why_not"], as_it_stands(live)

    run(go(), 400)


@pytest.mark.usefixtures("patient_emulator")
def test_a_faulted_machine_is_not_released_and_the_reason_is_said(tmp_path, monkeypatch):
    released = []
    real_power = powerverb.power
    monkeypatch.setattr(powerverb, "power", lambda live, msg, *a: (released.append(msg), real_power(live, msg, *a))[1])

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            flag = tmp_path / "end"
            k = await keeper(
                c, f"import os, time\nwhile not os.path.exists({str(flag)!r}): time.sleep(0.2)\n{EXIT_1}", tmp_path
            )
            await held(tmp_path)
            live.session.emulator.command("fault 2 lose_enable")  # (a drive loses its enable: the machine faults)
            await until(lambda: live.session.status().fault, 60)
            released.clear()
            flag.write_text("")
            _, said = await asyncio.wait_for(k.communicate(), 90)
            await asyncio.sleep(3.0)  # (the watchdog's passes)
            assert live.session.status().fault and live.session.status().state != "off"
            assert not [m for m in released if m.get("action") == "release"], (
                released
            )  # a fault holds power where it stands
            why = (live.idle.view(live.session) or {}).get("why_not")
            assert why and "fault" in why, live.idle.view(live.session)  # the hub's status
            assert why in said.decode(), said.decode()  # and the keeper's own output

    run(go(), 400)


@pytest.mark.usefixtures("patient_emulator")
def test_a_wait_said_by_another_client_while_the_machine_is_wound_down_does_not_stop_it():
    """#1890: jobdesk's bench release says `park --after 20` about a second after the job's keeper said `park --after 0`. Its lease stopped the park."""

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            live.idle.say(0)
            await until(lambda: isinstance(m := live.session.host.mode, realmove.Go) and m.park, START_S)
            move = live.session.host.mode
            assert isinstance(move, realmove.Go)
            b = await c.ws_connect("/ws?role=agent")
            await b.send_str(json.dumps({"type": "park", "after": 20, "id": "release"}))
            answer = await next_msg(b, "park", 30, id="release")
            assert answer["ok"] and live.session.host.mode is move, "said after the move: this run shows nothing"
            await until(lambda: live.session.status().state == "off", PARKED_S)
            assert realpark.at_park(live.session.host.measured())
            assert move.cut == "power release", "one move, ended by its own release"
            await b.close()

    run(go(), 400)
