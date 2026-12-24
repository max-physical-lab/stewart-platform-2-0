"""#1870: a person's "Take control" (`claim.take`) ends the bench hold of a running `jobdesk real` job for good. On the emulated machine through a hub, with the
real processes: the keeper (`python -m host.client.keeper`), its command and the client that command drives with are three processes, and the keeper's
connection and the client's are two, both naming the hold. The person is a GUI connection that renews its lease as the playground does."""

import asyncio
import json
import os
import signal
import sys
import threading
import time

import psutil
import pytest

from host.client import api
from host.client import keeper as keeper_mod
from host.served import realmove
from host.session import holding, powerverb

from hwc.serve.lease import LEASE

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
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)
    monkeypatch.delenv(holding.ENV, raising=False)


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


@pytest.mark.usefixtures("patient_emulator")
def test_a_takeover_ends_the_job_for_good_and_the_person_keeps_control(tmp_path, monkeypatch):
    released = []
    real_power = powerverb.power
    monkeypatch.setattr(powerverb, "power", lambda live, msg: (released.append(msg), real_power(live, msg))[1])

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


@pytest.mark.usefixtures("patient_emulator")
def test_a_hold_that_lapses_with_nobody_taking_over_is_taken_again_and_the_job_goes_on(tmp_path):
    """The keeper stopped for longer than its hold lives (a sleep, a starved computer): the hub calls the hold run out, and the keeper has it again."""

    async def go():
        async with emu_server(booted=True) as (c, _, _live):
            pumping(c)
            k = await job(
                c, tmp_path, 'echo $$ > "$W1870_PID"; while [ ! -e "$W1870_END" ]; do sleep 0.2; done; exit 7'
            )
            await until(lambda: (tmp_path / "pid").exists(), 90)
            k.send_signal(signal.SIGSTOP)
            await until(lambda: held() is None, holding.TTL_S + 15)
            k.send_signal(signal.SIGCONT)
            await until(lambda: held() == JOB, 3 * keeper_mod.RENEW_S)
            assert k.returncode is None
            (tmp_path / "end").write_text("")
            _, err = await asyncio.wait_for(k.communicate(), 90)
            assert k.returncode == 7, err.decode()

    run(go(), 400)


class _Hub:
    """The hub as the keeper hears it, a person having taken over after the hold was granted: its next word on that hold is `taken_over`."""

    def __init__(self, first: str = "granted"):
        self.first, self.heard = first, []

    def __call__(self, url, who=None):  # (api.Client(url, who=…))
        return self

    def ask(self, msg):
        self.heard.append(msg.get("action") or msg["type"])
        if len(self.heard) > 1 or self.first != "granted":
            raise api.Refused("taken_over: a person (playground) took the machine over", re="hold", code="taken_over")

    def claim(self):
        self.heard.append("claim")

    def frame(self, fresh=False):
        return {"host": {"power": {"state": "on"}}}

    def command(self, msg):
        self.heard.append(msg["type"])

    def close(self):
        pass


@pytest.fixture
def keep(monkeypatch):
    """`keep(hub, *argv)`: the keeper's main against a _Hub -> its exit code; the process's SIGTERM handler and SP2_HOLD are put back."""
    monkeypatch.setenv(holding.ENV, "outer")
    before = signal.getsignal(signal.SIGTERM)

    def start(hub, *argv):
        monkeypatch.setattr(api, "Client", hub)
        return keeper_mod.main(["--id", JOB, "--hub", "http://127.0.0.1:9", *argv])

    yield start
    signal.signal(signal.SIGTERM, before)


def test_a_job_that_ends_before_its_keeper_hears_of_the_takeover_leaves_the_machine_alone(keep, capsys):
    hub = _Hub()
    assert keep(hub, "--", "sh", "-c", "exit 5") == 5  # the command ended by itself: its own code
    assert hub.heard == ["hold", "release"], "nothing may be claimed or parked under the person's hands"
    assert "took the machine over" in capsys.readouterr().err


def test_a_keeper_told_to_stop_after_a_takeover_leaves_the_machine_alone(keep):
    hub = _Hub()
    threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)).start()
    with pytest.raises(SystemExit):
        keep(hub, "--", "sleep", "60")
    assert hub.heard == ["hold", "release"]


def test_a_window_with_no_command_ends_refused(keep, monkeypatch, capsys):
    monkeypatch.setattr(keeper_mod, "RENEW_S", 0.05)
    hub = _Hub()
    assert keep(hub) == REFUSED and hub.heard == ["hold", "renew"]
    assert "took the machine over" in capsys.readouterr().err


def test_a_command_that_ignores_its_end_is_killed(keep, monkeypatch, tmp_path):
    monkeypatch.setattr(keeper_mod, "RENEW_S", 1.0)
    monkeypatch.setattr(keeper_mod, "END_S", 0.5)
    pid = tmp_path / "pid"
    hub = _Hub()
    inner = f"trap '' TERM; echo $$ > {pid}; while :; do sleep 0.1; done"
    assert keep(hub, "--", "sh", "-c", 'sh -c "$1"; true', "job", inner) == REFUSED
    assert (now := state(int(pid.read_text()))) in ENDED, now
    assert hub.heard == ["hold", "renew"]


def test_an_id_a_person_took_over_from_is_not_waited_for(keep, monkeypatch):
    monkeypatch.setattr(keeper_mod, "RETRY_S", 0.0)
    hub = _Hub(first="taken over")
    with pytest.raises(api.Refused, match="took the machine over"):
        keep(hub, "--wait", "0.02", "--", "true")
    assert hub.heard == ["hold"]


def test_a_command_is_ended_however_deep_its_programs_are(keep, monkeypatch, tmp_path):
    """A REAL task is a script that runs `uv run python …`: the client is the shell's grandchild."""
    monkeypatch.setattr(keeper_mod, "RENEW_S", 1.0)
    pid = tmp_path / "pid"
    middle, client = 'sh -c "$1"; true', f"echo $$ > {pid}; exec sleep 60"
    assert keep(_Hub(), "--", "sh", "-c", 'sh -c "$1" job "$2"; true', "job", middle, client) == REFUSED
    assert (now := state(int(pid.read_text()))) in ENDED, now


def test_a_command_that_lost_the_bench_has_the_time_to_clean_up(keep, monkeypatch, tmp_path):
    monkeypatch.setattr(keeper_mod, "RENEW_S", 1.0)
    clean = tmp_path / "clean"
    script = f"trap 'sleep 1.5; echo done > {clean}; exit 0' TERM; while :; do sleep 0.1; done"
    assert keep(_Hub(), "--", "sh", "-c", script) == REFUSED
    assert clean.read_text() == "done\n"


def test_a_worker_in_a_session_of_its_own_is_let_finish(keep, monkeypatch, tmp_path):
    """tools/fw-flash.sh writes the board from one: cut short, the board has no firmware (#954)."""
    monkeypatch.setattr(keeper_mod, "RENEW_S", 1.5)
    monkeypatch.setattr(keeper_mod, "END_S", 0.5)
    flash = tmp_path / "flash"
    worker = f"import os, pathlib, time; os.setsid(); f = pathlib.Path({str(flash)!r}); f.write_text('begun'); time.sleep(4); f.write_text('whole')"
    assert keep(_Hub(), "--", "sh", "-c", '"$1" -c "$2"; true', "job", sys.executable, worker) == REFUSED
    assert flash.read_text() == "begun", "the keeper waited for the worker, or it had not begun"
    end = time.monotonic() + 15
    while flash.read_text() != "whole" and time.monotonic() < end:
        time.sleep(0.05)
    assert flash.read_text() == "whole"


def test_a_keeper_told_to_stop_while_it_ends_the_command_ends_it_at_once(keep, monkeypatch, tmp_path):
    monkeypatch.setattr(keeper_mod, "RENEW_S", 1.0)
    pid = tmp_path / "pid"
    stubborn = f"trap '' TERM; echo $$ > {pid}; i=0; while [ $i -lt 200 ]; do sleep 0.1; i=$((i + 1)); done"
    threading.Timer(2.5, os.kill, (os.getpid(), signal.SIGTERM)).start()
    began = time.monotonic()
    with pytest.raises(SystemExit):
        keep(_Hub(), "--", "sh", "-c", 'sh -c "$1"; true', "job", stubborn)
    assert time.monotonic() - began < 12, "the keeper waited for a command that ignores its end"
    assert (now := state(int(pid.read_text()))) in ENDED, now


class _OthersHub(_Hub):
    """The hold ran out and another job has the bench: refused with no `taken_over`."""

    def ask(self, msg):
        self.heard.append(msg.get("action") or msg["type"])
        if self.heard != ["hold"] and self.heard[-1] != "release":
            raise api.Refused("hold: the bench is held by another", re="hold")


def test_a_bench_that_went_to_another_job_is_no_persons_takeover(keep, monkeypatch, tmp_path):
    monkeypatch.setattr(keeper_mod, "RENEW_S", 1.0)
    pid, hub = tmp_path / "pid", _OthersHub()
    with pytest.raises(api.Refused, match="held by another"):
        keep(hub, "--", "sh", "-c", f"echo $$ > {pid}; exec sleep 60")
    assert (now := state(int(pid.read_text()))) in ENDED, now
    assert hub.heard == ["hold", "renew", "hold", "release", "claim", "park"]
