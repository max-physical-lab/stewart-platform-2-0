"""#1870: a person's "Take control" (`claim.take`) ends the bench hold of a running `jobdesk real` job for good. On the emulated machine through a hub, with the
real processes: the keeper (`python -m host.client.keeper`), its command and the client that command drives with are three processes, and the keeper's
connection and the client's are two, both naming the hold. The person is a GUI connection that renews its lease as the playground does."""

from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
import asyncio
import json
import os
import signal
import sys
import threading
import time

import psutil
import pytest

from hwc.serve.control.lease import LEASE

from host.client import api
from host.client import keeper as keeper_mod
from hwc.client import keeper as hwc_keeper
from host.served import realmove
from host.session import powerverb

from tests.realws import emu_server, enable_on, next_msg, pumping, run, until

JOB = "w1870"
REFUSED = 3  # the keeper's exit code when somebody else has the bench
BEATS = 3.4 * keeper_mod.RENEW_S  # wall s: three of the keeper's renewals and more after the takeover

# The job's client: it drives as an agent's script does, and one that is refused tries again on a new connection, for ever.
CLIENT = """
import os, pathlib, sys, time
from host.client.api import Client, Refused
while True:
    c = Client(sys.argv[1], who="agent")
    try:
        c.claim()
        pathlib.Path(os.environ["W1870_PID"]).write_text(str(os.getpid()))
        while True:
            c.command({"type": "mode", "mode": "idle"})
    except Refused:
        c.close()
        time.sleep(0.2)
"""


@pytest.fixture(autouse=True)
def _own_state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record and the park record are files of it)
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holdrecord.FILE)
    monkeypatch.delenv(holding.env, raising=False)


def state(pid: int) -> str:
    """The process's state once it has ended ("gone", or "zombie": its parent has not reaped it), else what it is after 5 s (a KILL is not instant)."""
    end = time.monotonic() + 5.0
    while True:
        try:
            now = psutil.Process(pid).status()
        except psutil.NoSuchProcess:
            return "gone"
        if now == psutil.STATUS_ZOMBIE or time.monotonic() >= end:
            return now
        time.sleep(0.02)


ENDED = ("gone", psutil.STATUS_ZOMBIE)


def held() -> str | None:
    """The live hold's id."""
    hold = holding.read(holding.record_path())
    return hold.id if hold else None


async def say(ws, **msg):
    await ws.send_str(json.dumps(msg))


async def person(c):
    """The playground's connection: role=gui with the server's own Origin."""
    ws = await c.ws_connect("/ws?role=gui", headers={"Origin": f"http://{c.server.host}:{c.server.port}"})
    return ws, (await next_msg(ws, "hello", 120))["you"]


async def machine_on(c, hub):
    a = await c.ws_connect("/ws?role=agent")
    await next_msg(a, "hello", 120)
    await say(a, type="claim")
    await enable_on(a, hub.live)
    await a.close()


async def job(c, tmp_path, command: str, *args: str):
    """The keeper as `jobdesk real -- sh SCRIPT` starts it: `command` is the script's text, so a shell stands between the keeper and the client."""
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "host.client.keeper",
        "--hub",
        str(c.server.make_url("")),
        "--id",
        JOB,
        "--who",
        "agent",
        "--",
        "sh",
        "-c",
        command,
        "job",
        *args,
        stderr=asyncio.subprocess.PIPE,
        env={
            **os.environ,
            "SP2_STATE_DIR": str(tmp_path),
            "W1870_PID": str(tmp_path / "pid"),
            "W1870_END": str(tmp_path / "end"),
        },
    )


async def watched(hub, secs: float, each=None) -> list:
    """[(s, who leads, the live hold's id)], a row per change, for `secs`; `each()` runs once a second meanwhile."""
    rows, t0, due = [], time.monotonic(), 0.0
    while (t := time.monotonic() - t0) < secs:
        if each is not None and t >= due:
            await each()
            due = t + 1.0
        now = (hub.lease.holder, held())
        if not rows or rows[-1][1:] != now:
            rows.append((round(t, 1), *now))
        await asyncio.sleep(0.05)
    return rows


def test_a_takeover_ends_the_job_for_good_and_the_person_keeps_control(tmp_path, monkeypatch):
    released = []
    real_power = powerverb.power
    monkeypatch.setattr(
        powerverb, "power", lambda live, msg, *page: (released.append(msg), real_power(live, msg, *page))[1]
    )

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            pumping(c)
            await machine_on(c, hub)
            k = await job(c, tmp_path, f'\'{sys.executable}\' -c "$1" "$2"; true', CLIENT, str(c.server.make_url("")))
            await until(lambda: (tmp_path / "pid").exists(), 90)
            client = int((tmp_path / "pid").read_text())
            assert held() == JOB
            released.clear()

            gui, me = await person(c)
            await say(gui, type="claim", action="take", who="playground")
            await until(lambda: hub.lease.holder == me)
            rows = await watched(hub, BEATS, each=lambda: say(gui, type="claim", who="playground"))
            assert [r[1:] for r in rows] == [(me, None)], f"the person is page {me}; (s, who leads, whose hold): {rows}"

            _, err = await asyncio.wait_for(k.communicate(), 60)
            assert k.returncode == REFUSED, err.decode()
            assert "a person (playground) took the machine over" in err.decode(), err.decode()
            assert (now := state(client)) in ENDED, f"the job's client outlived the job: it is {now}"
            assert live.session.status().state == "on" and not released, released  # neither released nor
            mode = live.session.host.mode
            assert not (isinstance(mode, realmove.Go) and mode.park), mode  # wound down
            home = list(live.session.ready()[0].home)
            await say(gui, type="move", target=home, speed=1.0, dry=True)
            assert (await next_msg(gui, "planned", 90))["dry"] is True  # the machine is the person's to use

            late = await c.ws_connect(f"/ws?role=agent&hold={JOB}")  # what is left of the job, elsewhere
            queued = await c.ws_connect("/ws?role=agent&hold=next")  # the next job in the queue
            await next_msg(late, "hello", 120)
            await next_msg(queued, "hello", 120)
            await say(gui, type="claim", who="playground")
            await say(queued, type="hold", why="the next job", who="other")
            assert (await next_msg(queued, "refused", re="hold"))["code"] == "person_has_control"
            await gui.close()  # the person gives it up
            await until(lambda: hub.lease.holder is None)
            for msg in (
                {"type": "claim"},
                {"type": "hold", "why": "again"},
                {"type": "hold", "action": "renew"},
                {"type": "hold", "action": "release"},
                {"type": "power", "action": "release"},
            ):
                await say(late, **msg)
                assert (await next_msg(late, "refused", re=msg["type"]))["code"] == "taken_over", msg
            assert live.session.status().state == "on"
            await until(lambda: hub.lease.clock() - hub.lease.last > LEASE)  # (their page did not come back)
            await say(queued, type="hold", why="the next job", who="other")
            assert (await next_msg(queued, "hold"))["ok"]
            await say(late, type="power", action="stop")  # (a Stop is everybody's)
            await until(lambda: live.session.status().state == "stopped")
            await late.close()
            await queued.close()

    run(go(), 400)


async def job_that_overslept(c, tmp_path, while_asleep):
    """A job whose keeper is stopped for longer than its hold lives (a sleep, a starved computer) and wakes after `while_asleep()`."""
    k = await job(c, tmp_path, 'echo $$ > "$W1870_PID"; while [ ! -e "$W1870_END" ]; do sleep 0.2; done; exit 7')
    await until(lambda: (tmp_path / "pid").exists(), 90)
    k.send_signal(signal.SIGSTOP)
    await until(lambda: held() is None, holdrecord.TTL_S + 15)
    await while_asleep()
    k.send_signal(signal.SIGCONT)
    return k


def test_a_hold_that_lapses_with_nobody_taking_over_is_taken_again_and_the_job_goes_on(tmp_path):
    async def go():
        async with emu_server(booted=True) as (c, _, _live):
            pumping(c)

            async def nothing():
                pass

            k = await job_that_overslept(c, tmp_path, nothing)
            await until(lambda: held() == JOB, 3 * keeper_mod.RENEW_S)
            assert k.returncode is None
            (tmp_path / "end").write_text("")
            _, err = await asyncio.wait_for(k.communicate(), 90)
            assert k.returncode == 7, err.decode()

    run(go(), 400)


def test_a_job_that_wakes_to_a_person_at_the_machine_has_lost_it(tmp_path):
    """The hold ran out and nobody led, so the page took the lease with a plain claim, no `claim.take`."""

    async def go():
        async with emu_server(booted=True) as (c, hub, _live):
            pumping(c)
            gui, me = await person(c)

            async def person_claims():
                await say(gui, type="claim", who="playground")
                await until(lambda: hub.lease.holder == me)

            k = await job_that_overslept(c, tmp_path, person_claims)
            rows = await watched(hub, BEATS, each=lambda: say(gui, type="claim", who="playground"))
            assert [r[1:] for r in rows] == [(me, None)], f"the person is page {me}; (s, who leads, whose hold): {rows}"
            _, err = await asyncio.wait_for(k.communicate(), 60)
            assert k.returncode == REFUSED and "a person (playground) took the machine over" in err.decode(), (
                err.decode()
            )
            await gui.close()

    run(go(), 400)


TAKEN = api.Refused("taken_over: a person (playground) took the machine over", re="hold", code="taken_over")


class Hub:
    """The hub as the keeper hears it: the hold is granted (`first`: or refused so), renewed until `lost()`, and from then on every word on it is `why`."""

    def __init__(self, first: Exception | None = None, why: Exception = TAKEN, lost=lambda: True):
        self.first, self.why, self.lost, self.heard = first, why, lost, []

    def __call__(self, url, who=None):  # (api.Client(url, who=…))
        return self

    def ask(self, msg, timeout=None, *, stir=True):
        self.heard.append(msg.get("action") or msg["type"])
        if len(self.heard) == 1:
            if self.first is not None:
                raise self.first
        elif self.lost():
            raise self.why

    def claim(self):
        self.heard.append("claim")

    def frame(self, fresh=False):
        return {"host": {"power": {"state": "on"}}}

    def close(self):
        pass


@pytest.fixture
def keep(monkeypatch):
    """`keep(hub, *argv)`: the keeper's main against a Hub -> its exit code; the process's SIGTERM handler and SP2_HOLD are put back."""
    monkeypatch.setenv(holding.env, "outer")
    before = signal.getsignal(signal.SIGTERM)

    def start(hub, *argv):
        monkeypatch.setattr(api, "Client", hub)
        return keeper_mod.main(["--id", JOB, "--hub", "http://127.0.0.1:9", *argv])

    yield start
    signal.signal(signal.SIGTERM, before)


def test_a_job_that_ends_before_its_keeper_hears_of_the_takeover_leaves_the_machine_alone(keep, capsys):
    hub = Hub()
    assert keep(hub, "--", "sh", "-c", "exit 5") == 5  # the command ended by itself: its own code
    assert hub.heard == ["hold", "release"], "nothing may be claimed or parked under the person's hands"
    assert "took the machine over" in capsys.readouterr().err


def test_a_keeper_told_to_stop_after_a_takeover_leaves_the_machine_alone(keep):
    hub = Hub()
    threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)).start()
    with pytest.raises(SystemExit):
        keep(hub, "--", "sleep", "60")
    assert hub.heard == ["hold", "release"]


def test_a_window_with_no_command_ends_refused(keep, monkeypatch, capsys):
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 0.05)
    hub = Hub()
    assert keep(hub) == REFUSED and hub.heard == ["hold", "renew"]
    assert "took the machine over" in capsys.readouterr().err


def test_a_command_that_ignores_its_end_is_killed_however_deep_it_runs(keep, monkeypatch, tmp_path):
    """A job is a shell, `uv` and python: the program is two processes below the command."""
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 1.0)
    monkeypatch.setattr(hwc_keeper, "END_S", 0.5)
    pid = tmp_path / "pid"
    hub = Hub(lost=pid.exists)
    inner = f"trap '' TERM; echo $$ > {pid}; while :; do sleep 0.1; done"
    assert keep(hub, "--", "sh", "-c", 'sh -c "$1" job "$2"; true', "job", 'sh -c "$1"; true', inner) == REFUSED
    assert (now := state(int(pid.read_text()))) in ENDED, now
    assert hub.heard[-1] == "renew"  # neither let go nor wound down


def test_a_command_that_lost_the_bench_has_the_time_to_clean_up(keep, monkeypatch, tmp_path):
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 0.2)
    ready, clean = tmp_path / "ready", tmp_path / "clean"
    job_ = f"trap 'sleep 1; : > {clean}; exit' TERM; : > {ready}; while :; do sleep 0.1; done"
    assert keep(Hub(lost=ready.exists), "--", "sh", "-c", job_) == REFUSED
    assert clean.exists(), "killed in the middle of its clean-up"


def test_a_term_while_the_command_is_ended_does_not_lift_the_limit(keep, monkeypatch, tmp_path):
    """The command answers its end with a TERM to the keeper (a cancelled task's lands there too) and goes on."""
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 0.2)
    monkeypatch.setattr(hwc_keeper, "END_S", 1.5)
    pid = tmp_path / "pid"
    job_ = f"trap 'kill -TERM $PPID' TERM; echo $$ > {pid}; i=0; while [ $i -lt 150 ]; do sleep 0.1; i=$((i+1)); done"
    t0 = time.monotonic()
    assert keep(Hub(lost=pid.exists), "--", "sh", "-c", job_) == REFUSED
    assert time.monotonic() - t0 < 10.0
    assert (now := state(int(pid.read_text()))) in ENDED, now


def test_a_job_whose_bench_went_to_another_is_ended_and_lets_go_as_any_end_does(keep, monkeypatch, tmp_path, capsys):
    """Its hold ran out and another job has the bench. No person is at the machine: whether it is let go and wound down is the hub's to say."""
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 0.2)
    pid = tmp_path / "pid"
    hub = Hub(why=api.Refused("hold: the bench is held by other (the next job)", re="hold"), lost=pid.exists)
    client = f"echo $$ > {pid}; while :; do sleep 0.1; done"
    assert keep(hub, "--", "sh", "-c", 'sh -c "$1"; true', "job", client) == REFUSED
    assert (now := state(int(pid.read_text()))) in ENDED, (
        f"its client would drive on once the bench is free: it is {now}"
    )
    assert hub.heard[-4:] == ["hold", "release", "claim", "park"], hub.heard
    assert "held by other (the next job)" in capsys.readouterr().err


@pytest.mark.parametrize("why", [TAKEN, api.Refused("hold: the bench is held by other (a job)", re="hold")])
def test_a_bench_that_is_not_granted_ends_the_keeper_refused_in_one_line(keep, monkeypatch, tmp_path, capsys, why):
    monkeypatch.setattr(hwc_keeper, "RETRY_S", 0.0)
    ran = tmp_path / "ran"
    hub = Hub(first=why)
    assert keep(hub, "--wait", "0", "--", "touch", str(ran)) == REFUSED and not ran.exists()
    assert hub.heard == ["hold"] and capsys.readouterr().err == f"bench: {why}\n"


def test_an_id_a_person_took_over_from_is_not_waited_for(keep, monkeypatch):
    monkeypatch.setattr(hwc_keeper, "RETRY_S", 0.0)
    hub = Hub(first=TAKEN, why=TAKEN)
    assert keep(hub, "--wait", "0.02", "--", "true") == REFUSED
    assert hub.heard == ["hold"]
