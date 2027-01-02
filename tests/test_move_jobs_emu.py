"""The Move jobs' journal (host/served/jobs.py) on the served emulated machine, through the ws: a move's reply names its job; another page, which
holds no lease, finds it by `job` (its record: ended, done, by the mover) and by `job` with a list, the lease and the machine's trajectories as they
were; a Stop's end says `stopped`; a journal that cannot take the intent refuses the move before its install, the refusal naming the job, and a
Stop still works; an id the journal does not hold is `not_found`."""

import json
import threading
from typing import Any

from tests.poses import HOME
from host.rtclient.conn import RtRpcRefused
from hwc.ops import appendlog
from host.served import jobs
from hwc.serve.machine import jobs as hwc_jobs
from hwc.serve.machine.modes import Hold

from tests.realws import emu_server, enable_on, next_msg, run, until

Z0 = float(HOME[2])


def _move(z: float, speed: float = 1.0) -> dict:
    return {"type": "move", "target": [0, 0, z, 0, 0, 0], "speed": speed}


def _sent(live) -> list:
    """The trajectories the host sends the daemon from now on (the client's own call, counted)."""
    client: Any = live.session.runner.machine.client
    load, sent = client.load_trajectory, []

    def counted(*a, **k):
        sent.append(a)
        return load(*a, **k)

    client.load_trajectory = counted
    return sent


async def _page(c, who: str | None = None):
    """(a page, its id): claimed under `who` when given, else a reader that never claims."""
    ws = await c.ws_connect("/ws")
    me = (await next_msg(ws, "hello"))["you"]
    if who is not None:
        await ws.send_str(json.dumps({"type": "claim", "who": who}))
    return ws, me


async def _ask(ws, msg: dict, n: list) -> dict:
    n[0] += 1
    await ws.send_str(json.dumps({**msg, "type": "job", "id": f"q{n[0]}"}))
    return (await next_msg(ws, "job", id=f"q{n[0]}", timeout=30))["data"]


def test_a_move_is_found_by_another_page_and_a_stopped_one_says_so():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, me = await _page(c, who="client-x")
            await until(lambda: hub.lease.holder == me)
            await enable_on(x, live, 30)
            await x.send_str(json.dumps(_move(Z0 + 4)))
            planned = await next_msg(x, "planned", timeout=90)
            job = planned["job"]
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120)
            moved = live.idle.moved
            assert moved is not None and moved["job"] == job and moved["outcome"] == "done"

            y, _ = await _page(c)
            n = [0]
            sent = _sent(live)
            listed = await _ask(y, {}, n)
            assert listed["jobs"][0]["job"] == job and listed["journal"]["jobs"] >= 1
            record = await _ask(y, {"job": job}, n)
            assert (record["status"], record["outcome"], record["stopped"]) == ("ended", "done", False)
            assert record["by"]["who"] == "client-x" and record["by"]["page"] == me
            assert [r["event"] for r in record["evidence"]] == ["intent", "outcome"]
            assert abs(record["target"][2] - (Z0 + 4)) < 1e-9
            for _ in range(3):
                await _ask(y, {"list": 5}, n)
            assert hub.lease.holder == me and not sent  # (a lookup takes nothing, sends nothing)

            await x.send_str(json.dumps(_move(Z0 + 8, speed=0.2)))
            stopped_job = (await next_msg(x, "planned", timeout=90))["job"]
            await until(lambda: len(sent) == 1, 30)  # (under way: the counter sees a real move)
            await x.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state == "stopped", 10)
            await until(lambda: live.jobs.record(stopped_job)["status"] == "ended", 10)
            record = await _ask(y, {"job": stopped_job}, n)  # (stopped: a lookup in any state)
            assert (record["status"], record["stopped"]) == ("ended", True)
            await y.send_str(json.dumps({"type": "job", "job": job + "0"}))
            refused = await next_msg(y, "refused", re="job", timeout=30)
            assert refused["code"] == "not_found" and "jobs since" in refused["message"]
            await x.close()
            await y.close()

    run(go(), 300)


def test_a_journal_that_cannot_take_the_intent_refuses_the_move_and_a_stop_still_works(tmp_path):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, me = await _page(c, who="client-x")
            await until(lambda: hub.lease.holder == me)
            await enable_on(x, live, 30)
            (tmp_path / "file").write_text("")
            live.jobs = jobs.Journal(tmp_path / "file" / "jobs.jsonl")  # (its folder is a file: every append fails)
            sent = _sent(live)
            await x.send_str(json.dumps(_move(Z0 + 4)))
            refused = await next_msg(x, "refused", re="move", timeout=90)
            assert refused["code"] == "journal_unsaved" and "job journal" in refused["message"] and refused["job"]
            assert not sent and live.session.mode != "move"  # (nothing was installed)
            n = [0]
            record = await _ask(x, {"job": refused["job"]}, n)
            assert record["status"] == "not_sent" and "unread" in record["journal"]
            await x.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state == "stopped", 10)
            await x.close()

    run(go(), 300)


def test_a_release_or_mode_idle_sent_while_the_intent_is_saved_sends_nothing(monkeypatch):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, me = await _page(c, who="client-x")
            await until(lambda: hub.lease.holder == me)
            await enable_on(x, live, 30)
            sent = _sent(live)
            real, saving, saved = appendlog.append_log, threading.Event(), threading.Event()

            def slow(path, row):
                if row["event"] == "intent":
                    saving.set()
                    saved.wait(30)
                real(path, row)

            monkeypatch.setattr(appendlog, "append_log", slow)
            monkeypatch.setattr(hwc_jobs, "INTENT_WAIT_S", 30.0)
            for end, why in (
                ({"type": "mode", "mode": "idle"}, "superseded by mode idle"),
                ({"type": "power", "action": "release"}, "superseded by release"),
            ):
                saving.clear()
                saved.clear()
                await x.send_str(json.dumps(_move(Z0 + 4)))
                await until(saving.is_set, 90)
                watch = live.planning
                assert watch is not None
                await x.send_str(json.dumps(end))
                await until(lambda w=watch: w.work.over is not None, 10)
                saved.set()
                refused = await next_msg(x, "refused", re="move", timeout=30)
                assert refused["message"] == f"not run: {why}"
                record = live.jobs.record(refused["job"])
                assert (record["status"], record["reason"]) == ("not_sent", f"not run: {why}")
            await until(lambda: live.session.status().state != "on", 30)  # (the Release itself ran)
            assert not sent
            await x.close()

    run(go(), 300)


async def _moving(x, live, z: float) -> str:
    """The job of a slow Move to `z`, under way."""
    await enable_on(x, live, 30)
    await x.send_str(json.dumps(_move(z, speed=0.2)))
    job = (await next_msg(x, "planned", timeout=90))["job"]
    await until(lambda: live.session.runner.orders.path_of(live.session.host.mode) is not None, 30)
    return job


async def _outcome(live, job: str) -> dict:
    await until(lambda: live.jobs.record(job)["status"] == "ended", 30)
    return live.jobs.record(job)["evidence"][-1]


def test_the_outcome_says_why_when_the_daemon_refused_the_move_or_a_guard_tripped_on_it():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, me = await _page(c, who="client-x")
            await until(lambda: hub.lease.holder == me)
            await enable_on(x, live, 30)
            client: Any = live.session.runner.machine.client
            load = client.load_trajectory

            def refuse(*a, **k):
                raise RtRpcRefused("trajectory refused: discontinuous start")

            client.load_trajectory = refuse
            await x.send_str(json.dumps(_move(Z0 + 4)))
            refused = await next_msg(x, "refused", re="move", timeout=90)
            assert "refused it: trajectory refused: discontinuous start" in refused["message"]
            assert live.jobs.record(refused["job"])["status"] == "not_sent"

            # 10 mm in one spacing half way: about 5 deg of crank, where the daemon's guard takes 2 a tick
            def jump(traj_id, dt, poses, *a, **k):
                at = len(poses) // 2
                stepped = [[*p[:2], p[2] + 10.0, *p[3:]] for p in poses[at:]]
                return load(traj_id, dt, [*poses[:at], *stepped], *a, **k)

            client.load_trajectory = jump
            tripped = await _outcome(live, await _moving(x, live, Z0 + 8))
            assert tripped["outcome"] != "done" and tripped["why"].startswith("guard trip: "), tripped
            await x.close()

    run(go(), 300)


def test_the_outcome_says_why_when_the_motor_power_was_cut_under_the_move():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, me = await _page(c, who="client-x")
            await until(lambda: hub.lease.holder == me)
            job = await _moving(x, live, Z0 + 8)
            await x.send_str(json.dumps({"type": "power", "action": "motor", "state": "off"}))
            cut = await _outcome(live, job)
            # the command's own hold, or the watchdog's when it sees the drives go first
            assert cut["outcome"] != "done" and cut.get("why"), cut
            assert cut["why"] == "motor power off" or cut["why"].startswith("because the machine left `on`"), cut
            await x.close()

    run(go(), 300)
