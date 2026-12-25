"""The move-job record's acceptance (the coordinator's move-job contract, outside this repo: its "Acceptance" 1-7), black-box on the
emulated machine.

Each test is one acceptance item, named after it. The hub runs as a process of its own and is stopped, killed and restarted on one state
directory (tests/jobhub.py); everything is read through `python -m host.client` (`job <id>`, `job --list [N]`, `status`), the pages'
messages and frames (`planned`, `moved`, `power_can`, `next`, `lease`), the journal the contract names (`<state>/jobs.jsonl`) and the
dispatch counter: the trajectories the daemon was told to start, as the tap between the hub and its daemon recorded them
(tests/daemontap.py), never the host's own bookkeeping. The expected answers are the contract's words, written here before any
implementation existed; tests/test_move_job_control_emu.py shows the counter itself is right.

The kill of item 3 is placed by events, not by a sleep: a slow Move (SLOW of the fastest) is killed once its `planned` has come (which the
host sends after the install, so after the intent row the contract puts before it) and a frame shows it under way, the page that sent
it still connected (a page that leaves ends its move). Its intent row is read from the journal before the kill and the absence of its
outcome after it, so a kill that came too late fails as the harness's error, not as the contract's."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest

from host.base.refused import Refused
from host.client.api import START
from tests.jobhub import JOURNAL, SLOW, Hub, during, events, go, names, page, record, records, same, under_way, verdict
from tests.realws import loaded, rested

pytestmark = pytest.mark.slow

OLD_PLANNED = {
    "type",
    "to",
    "T",
    "Tmin",
    "binding",
    "dry",
}  # `planned` as host/served/realmove.py start sends it at 3071d8a7c
OLD_MOVED = {
    "outcome",
    "t",
}  # `moved` as host/served/realmove.py ended and realhold._moved give it at 3071d8a7c ("why", "stopped" when said)
POWER_ACTIONS = {
    "enable",
    "release",
    "clear",
    "reboot",
    "stop",
}  # frame.power_can's keys (host/safety/powerrules.py can_all)
COVERAGE_S = 5.0  # s: a time said as the journal's reach, against its first row's `t`


@pytest.fixture
def hub(tmp_path):
    h = Hub(tmp_path)
    yield h
    h.close()


def who(role: str) -> str:
    return f"acc-{role}-{uuid.uuid4().hex[:8]}"


def ready(hub: Hub) -> None:
    hub.start()
    hub.bring_on()


def look(hub: Hub, job_id: str, y: str) -> dict:
    return record(hub.cli("job", job_id, who=y))


def listed(hub: Hub, y: str, n: int | None = None) -> list[dict]:
    return records(hub.cli("job", "--list", *(() if n is None else (str(n),)), who=y))


def rows_of(rec: dict, job_id: str) -> list[dict]:
    rows = rec.get("evidence") or []
    assert rows and all(r.get("job") == job_id for r in rows), f"{job_id}'s evidence holds rows of another job: {rows}"
    return rows


def row(rows: list[dict], event: str) -> dict:
    found = [r for r in rows if r.get("event") == event]
    assert len(found) == 1, f"want one {event} row: {rows}"
    return found[0]


def test_1_a_move_from_x_is_found_by_y_ended_done_by_x(hub: Hub) -> None:
    """Acceptance 1: a Move from client X ends at its target; client Y runs `job --list`, then `job <id>`: ended, done, by X."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    with page(hub, who("x")) as x:
        go(x, home)
        before = time.time()
        plan, end, _ = go(x, up)
        after = time.time()
        assert end["outcome"] == "done", f"(harness) X's move did not arrive: {end}"
        mine = [r for r in listed(hub, y) if same(r.get("target"), up)]
        assert len(mine) == 1, f"`job --list` has not one record of the move to {up}: {mine}"
        rec = look(hub, mine[0]["job"], y)
        assert rec["job"] == mine[0]["job"] and rec["status"] == "ended", rec
        assert verdict(rec) == ("done", False), rec
        assert names(rec["by"], x) and y not in json.dumps(rec["by"]), (
            f"`by` is not X ({x.who}, page {x.you}): {rec['by']}"
        )
        assert same(rec["target"], up) and before - 5.0 <= rec["t"] <= after + 5.0, rec
        rows = rows_of(rec, rec["job"])
        assert {"intent", "outcome"} <= set(events(rec)) and all(r.get("kind") == "move" for r in rows), rows
        assert row(rows, "outcome").get("outcome") == "done", rows
        assert plan.get("job") == rec["job"], f"X's planned does not carry the job Y found: {plan}"
    assert len(hub.started()) == 2, f"two Moves, and lookups that dispatch nothing: {hub.taps()}"


def moved_since(t: float):
    """A frame whose `moved` was said at or after link time `t`."""
    return lambda f: ((f["host"].get("moved") or {}).get("t") or -1) >= t


def stopped_part_way(hub: Hub, x, target) -> tuple[dict, dict]:
    """A slow Move to `target` that a Stop ends under way (its `planned` and `moved`); the machine enabled again after it."""
    t = x.frame()["t"]
    plan = x.move(target, SLOW, timeout=loaded(START))
    hub.watch(under_way, 60.0, "the Move under way")
    x.power("stop", loaded(60))
    moved = hub.watch(moved_since(t), 30.0, "its moved after the Stop")["host"]["moved"]
    assert moved.get("stopped") is True and moved["outcome"] == "short", (
        f"(harness) the Move was not stopped short: {moved}"
    )
    hub.watch(rested(), 30.0, "Enable offered once the platform is at rest")
    x.power("enable", loaded(60))
    return plan, moved


def test_2_two_moves_to_the_same_target_each_answer_their_own_outcome(hub: Hub) -> None:
    """Acceptance 2: Moves A then B to the same target, both ended; A's lookup answers A's own outcome, never B's. A is stopped part way
    (ended short, stopped) and B arrives (ended done), so the two outcomes differ."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    with page(hub, who("x")) as x:
        go(x, home)
        plan_a, moved_a = stopped_part_way(hub, x, up)
        plan_b, end_b, moved_b = go(x, up)
        assert end_b["outcome"] == "done", f"(harness) B did not arrive: {end_b}"
    both = [r for r in listed(hub, y) if same(r.get("target"), up)]
    assert len(both) == 2, f"`job --list` has not two records of the moves to {up}: {both}"
    assert both[0]["t"] > both[1]["t"], f"`job --list` is not newest first: {both}"
    rec_b, rec_a = look(hub, both[0]["job"], y), look(hub, both[1]["job"], y)
    assert rec_a["job"] != rec_b["job"], (rec_a, rec_b)
    assert (rec_a["status"], verdict(rec_a)) == ("ended", ("short", True)), (
        f"A's lookup is not A's own outcome: {rec_a}"
    )
    assert (rec_b["status"], verdict(rec_b)) == ("ended", ("done", False)), rec_b
    rows_a, rows_b = rows_of(rec_a, rec_a["job"]), rows_of(rec_b, rec_b["job"])
    assert row(rows_a, "outcome")["t"] <= row(rows_b, "intent")["t"], (rows_a, rows_b)
    assert (plan_a.get("job"), plan_b.get("job")) == (rec_a["job"], rec_b["job"]), (plan_a, plan_b)
    assert (moved_a.get("job"), moved_b and moved_b.get("job")) == (rec_a["job"], rec_b["job"]), (moved_a, moved_b)
    assert len(hub.started()) == 3, (
        f"three Moves, and a Stop, an Enable and lookups that dispatch nothing: {hub.taps()}"
    )


def journaled(hub: Hub, job_id: str) -> list[str]:
    """The events the journal holds for `job_id`, in its order."""
    return [str(r.get("event")) for r in hub.journal() if r.get("job") == job_id]


def job_of(plan: dict, name: str) -> str:
    job_id = plan.get("job")
    assert isinstance(job_id, str) and job_id, f"{name}'s planned carries no job id: {plan}"
    return job_id


def killed_under_way(hub: Hub, x, target) -> str:
    """A slow Move to `target` (the second the daemon is told to start) and the hub killed while it is under way, between its intent and
    its outcome (module docstring); the Move's job id."""
    a = job_of(x.move(target, SLOW, timeout=loaded(START)), "A")
    hub.watch(under_way, 60.0, "A under way")
    assert len(hub.started()) == 2 and same(hub.sent_targets()[-1], target), (
        f"(harness) A is not with the daemon: {hub.taps()}"
    )
    assert journaled(hub, a) == ["intent"], hub.journal()
    hub.kill()
    assert "outcome" not in journaled(hub, a), f"(harness) the kill came after A's outcome: {journaled(hub, a)}"
    return a


def test_3_a_host_killed_between_intent_and_outcome_leaves_the_move_unknown(hub: Hub) -> None:
    """Acceptance 3: the host killed after A's intent and before its outcome, then restarted: `job <A>` is unknown; a later Move B to the same
    target ends done, and `job <A>` is still unknown. The restart dispatches nothing (acceptance 5)."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    with page(hub, who("x")) as x:
        go(x, home)
        a = killed_under_way(hub, x, up)
    sent = len(hub.started())
    ready(hub)
    assert len(hub.started()) == sent, f"the restarted hub dispatched: {hub.taps()[-3:]}"
    rec = look(hub, a, y)
    assert rec["status"] == "unknown" and events(rec) == ["intent"], rec
    assert [r["status"] for r in listed(hub, y) if r["job"] == a] == ["unknown"]
    with page(hub, who("x2")) as x2:
        go(x2, home)
        plan_b, end_b, _ = go(x2, up)
        assert end_b["outcome"] == "done", f"(harness) B did not arrive: {end_b}"
    b = job_of(plan_b, "B")
    rec_b, rec_a = look(hub, b, y), look(hub, a, y)
    assert b != a and (rec_b["status"], verdict(rec_b)) == ("ended", ("done", False)), rec_b
    assert row(rows_of(rec_b, b), "intent").get("boot") != row(rows_of(rec_a, a), "intent").get("boot"), (rec_a, rec_b)
    assert rec_a["status"] == "unknown" and events(rec_a) == ["intent"], f"B's success filled A in: {rec_a}"
    assert len(hub.started()) == sent + 2 and [same(p, up) for p in hub.sent_targets()[-2:]] == [False, True], (
        hub.taps()
    )


def test_3_the_command_line_names_the_job_of_a_move_its_hub_died_under(hub: Hub) -> None:
    """Beside acceptance 3 (#2025): `move` on the command line, its hub killed while it waits for the end: its document carries the job id, and
    `job <id>` finds that Move after the restart."""
    ready(hub)
    up, y = hub.above_home(5.0), who("y")
    words = ("move", "--target=" + ",".join(f"{v:.4f}" for v in up), "--speed", f"{SLOW:g}")
    with ThreadPoolExecutor(1) as pool:
        doc = pool.submit(hub.cli, *words, who=who("x"))
        hub.watch(under_way, 120.0, "the Move under way")
        hub.kill()
        error = doc.result(loaded(120))["error"]
    assert error["code"] == "connection" and journaled(hub, error["job"]) == ["intent"], (error, hub.journal())
    hub.start()
    rec = look(hub, error["job"], y)
    assert rec["status"] == "unknown" and same(rec["target"], up, 1e-3), rec


def test_3_a_host_shut_down_in_order_mid_move_says_so_after_the_restart(hub: Hub) -> None:
    """Beside acceptance 3: the hub ended as a deploy ends it (TERM) while A runs knows why A ended: `job <A>` is ended, with that reason,
    after the restart."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    with page(hub, who("x")) as x:
        go(x, home)
        a = job_of(x.move(up, SLOW, timeout=loaded(START)), "A")
        hub.watch(under_way, 60.0, "A under way")
        hub.stop()
    assert journaled(hub, a) == ["intent", "outcome"], hub.journal()
    hub.start()
    rec = look(hub, a, y)
    assert (rec["status"], verdict(rec)) == ("ended", ("stale", False)), rec
    assert row(rows_of(rec, a), "outcome")["why"].startswith("the hub shut down"), rec


@contextlib.contextmanager
def unwritable(path: Path):
    """`path` read-only, and immutable where the system has file flags (no append, no rename over it); restored after."""
    mode, flags = path.stat().st_mode, hasattr(os, "chflags")
    path.chmod(0o444)
    if flags:
        os.chflags(path, stat.UF_IMMUTABLE)
    try:
        yield
    finally:
        if flags:
            os.chflags(path, 0)
        path.chmod(stat.S_IMODE(mode))


def test_4_an_unwritable_journal_refuses_the_move_before_install_and_stop_still_works(hub: Hub) -> None:
    """Acceptance 4: with the journal unwritable a Move is refused before install, its reason naming the journal (or `job` showing it
    not_sent); nothing reaches the daemon; Stop still works, and so do the read verbs."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    path = hub.state / JOURNAL
    with page(hub, who("x")) as x:
        go(x, home)
        assert path.is_file(), f"no journal at {path} after a Move: {sorted(p.name for p in hub.state.iterdir())}"
        sent, before = len(hub.started()), path.read_bytes()
        with unwritable(path):
            mark = len(x.planned)
            try:
                plan = x.move(up, timeout=loaded(START))
            except Refused as e:
                said = str(e)
            else:
                raise AssertionError(f"a Move with the journal unwritable was admitted: {plan}")
            assert len(x.planned) == mark and hub.frame()["host"]["move"] is None, "the refused Move was installed"
            assert len(hub.started()) == sent and path.read_bytes() == before, hub.taps()
            if not re.search(r"journal|jobs\.jsonl", said, re.I):
                newest = [r for r in listed(hub, y) if same(r.get("target"), up)][:1]
                assert [r.get("status") for r in newest] == ["not_sent"], (
                    f"the refusal names no journal: {said!r}; {newest}"
                )
            x.power("stop", loaded(60))
            assert hub.frame()["host"]["power"]["state"] == "stopped"
            assert hub.cli("status", who=y)["ok"] and listed(hub, y), "a read verb failed with the journal unwritable"


def lookups_leave_the_lease(hub: Hub, x, a: str, y: str) -> None:
    """Y's `job` and `job --list` while X holds the lease, then while X's lease runs down: X stays the holder and no lookup renews it."""
    doc, blocks = during(hub, ("job", a), y)
    assert record(doc)["job"] == a and {b.get("holder") for b in blocks} == {x.you}, blocks
    x.let_go()
    hub.watch(lambda f: (f["lease"].get("ttl") or 0) <= 3.5, 30.0, "X's lease no longer renewed")
    for words in (("job", "--list"), ("job", a)):
        doc, blocks = during(hub, words, y)
        assert doc["ok"] and {b.get("holder") for b in blocks} == {x.you}, f"a lookup took the lease: {blocks}"
        ttl = [b["ttl"] for b in blocks]
        assert all(t1 <= t0 + 0.05 for t0, t1 in zip(ttl, ttl[1:], strict=False)), f"a lookup extended the lease: {ttl}"


def test_5_restarts_lookups_and_reconnects_dispatch_nothing_and_leave_the_lease(hub: Hub) -> None:
    """Acceptance 5: only real Move commands reach the daemon; restarts, repeated `job` and `job --list`, and reconnecting clients add 0;
    a lookup neither takes nor extends the lease."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    with page(hub, who("x")) as x:
        go(x, home)
        go(x, up)
        a = [r for r in listed(hub, y) if same(r.get("target"), up)][0]["job"]
        for _ in range(3):
            assert look(hub, a, y)["status"] == "ended" and listed(hub, y, 5)
        assert len(hub.started()) == 2, hub.taps()
        lookups_leave_the_lease(hub, x, a, y)
    for name in ("x2", "x3"):
        with page(hub, who(name)):
            pass
    assert len(hub.started()) == 2, f"reconnecting clients dispatched: {hub.taps()}"
    for end in (hub.stop, hub.kill):
        end()
        ready(hub)
        assert len(hub.started()) == 2, f"a restart ({end.__name__}) dispatched: {hub.taps()}"
        assert verdict(look(hub, a, y)) == ("done", False) and listed(hub, y)
    with page(hub, who("x4")) as x4:
        go(x4, home)
    assert len(hub.started()) == 3, f"the next real Move counts once: {hub.taps()}"


def coverage_said(doc: dict, first: dict) -> bool:
    """Whether a not_found document says how far back the journal goes: its first job's id, or its first row's time (s, or ISO 8601)."""
    text = json.dumps(doc)
    if first.get("job") and first["job"] in text:
        return True
    t0, found = float(first["t"]), []

    def walk(v: object) -> None:
        if isinstance(v, dict):
            for w in v.values():
                walk(w)
        elif isinstance(v, list):
            for w in v:
                walk(w)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            found.append(float(v))
        elif isinstance(v, str):
            for m in re.findall(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?", v):
                with contextlib.suppress(ValueError):
                    stamp = datetime.fromisoformat(m.replace("Z", "+00:00"))
                    found.append(stamp.timestamp())
            found.extend(float(m) for m in re.findall(r"\d{9,}(?:\.\d+)?", v))

    walk(
        {k: v for k, v in doc.items() if k != "state"}
    )  # (the machine's digest is not the answer: its numbers are the frame's)
    return any(abs(v - t0) <= COVERAGE_S for v in found)


def test_6_an_unknown_id_is_not_found_with_the_journal_coverage(hub: Hub) -> None:
    """Acceptance 6: `job <unknown id>` is ok false, code not_found, says how far back the journal goes, and never answers the nearest Move."""
    ready(hub)
    home, up, y = hub.home(), hub.above_home(5.0), who("y")
    with page(hub, who("x")) as x:
        go(x, home)
        go(x, up)
    newest = listed(hub, y)[0]["job"]
    parts = re.fullmatch(r"(.*)-(\d+)", newest)
    assert parts, f"a job id is not <boot_id>-<n>: {newest!r}"
    boot, n = parts.groups()
    assert hub.journal(), f"no rows in {hub.state / JOURNAL}"
    first = min(hub.journal(), key=lambda r: r["t"])
    for missing in (f"{boot}-{int(n) + 1}", "acc-no-such-job-1"):
        doc = hub.cli("job", missing, who=y)
        err = doc.get("error") or {}
        assert doc["ok"] is False and "not_found" in (err.get("code"), err.get("cause")), doc
        assert "status" not in json.dumps(doc.get("result") or {}), f"a guess was answered for {missing}: {doc}"
        assert coverage_said(doc, first), f"`job {missing}` does not say how far back the journal goes ({first}): {doc}"
    assert len(hub.started()) == 2, hub.taps()


def test_7_planned_moved_power_can_and_next_keep_their_fields_and_meaning(hub: Hub) -> None:
    """Acceptance 7: `planned`, `moved`, `power_can` and `next` keep their fields and meaning; the old client's `move` and `status` still
    read them; the job id is an addition beside them (interface 1)."""
    ready(hub)
    home, up = hub.home(), hub.above_home(5.0)
    f = hub.frame()
    can, nxt = f["power_can"], f["host"]["power"]["next"]
    assert set(can) == POWER_ACTIONS and all(v is None or isinstance(v, (str, dict)) for v in can.values()), can
    assert isinstance(nxt, list) and all(isinstance(s, str) for s in nxt), nxt
    with page(hub, who("x")) as x:
        t_cmd = x.frame()["t"]
        plan, end, moved = go(x, home)
    assert OLD_PLANNED <= set(plan) and (plan["type"], plan["to"], plan["dry"]) == ("planned", x.you, False), plan
    assert 0 < plan["Tmin"] <= plan["T"], plan
    assert moved is not None and OLD_MOVED <= set(moved) and moved["outcome"] == "done" and moved["t"] >= t_cmd, moved
    assert end["outcome"] == "done", f"the client's own reading of `moved`: {end}"
    doc = hub.cli("move", "--target", ",".join(f"{v:g}" for v in up), who=who("old"))
    assert doc["ok"] and doc["result"]["outcome"] == "done" and {"T", "Tmin"} <= set(doc["result"]), doc
    state = hub.cli("status", who=who("old"))["state"]
    assert state["power"] == "on" and isinstance(state["next"], list), state
    assert isinstance(plan.get("job"), str) and plan["job"], f"`planned` carries no job: {plan}"
    assert moved.get("job") == plan["job"], f"`moved` does not carry its Move's job: {moved}"
