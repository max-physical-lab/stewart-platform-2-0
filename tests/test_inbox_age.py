"""#1122 (#1109): a drive command that waited in the hub's inbox with no command running is refused, not run late, and one that waited behind a
running command (or is urgent) is not."""

from __future__ import annotations

from host.contract import verbs
from host.served.inboxage import BOUND, Waiting
from tests.livestub import double_live

POLICY = verbs.policy_for("real")
DRIVE = {"type": sorted(t for t in POLICY.drives if t not in {v.type for v in verbs.rows() if v.stop_now})[0]}
STOP = {"type": "power", "action": "stop"}


class _Clock:
    t = 100.0

    def __call__(self) -> float:
        return self.t


def test_the_bound_is_the_g474s_own_host_silence_budget():
    assert BOUND == 0.25  # FW_USB_QUIET (fw_cfg.h): the one source


def test_a_drive_that_waited_idle_past_the_bound_is_stale_and_a_fresh_one_is_not():
    clock = _Clock()
    w = Waiting(clock)
    old, new = dict(DRIVE), dict(DRIVE)
    w.queued(old)
    clock.t += 13.0  # the thread was starved for 13 s (#1109)
    w.queued(new)
    clock.t += 0.01
    assert "13.0 s" in w.refusal(old, POLICY) and w.refusal(new, POLICY) == ""


def test_time_spent_running_another_command_is_not_waiting():
    clock = _Clock()
    w = Waiting(clock)
    first, second = dict(DRIVE), dict(DRIVE)
    w.queued(first)
    w.queued(second)
    clock.t += 120.0  # the first runs for 120 s (a certification): its page is told when it is done
    assert w.refusal(first, POLICY)  # (it waited with nothing running: nothing was said to have run)
    w.ran(120.0)
    assert w.refusal(second, POLICY) == ""


def test_an_urgent_command_and_a_non_drive_are_never_stale():
    clock = _Clock()
    w = Waiting(clock)
    read = {"type": "ping"}
    w.queued(STOP)
    w.queued(read)
    clock.t += 30.0
    assert w.refusal(STOP, POLICY) == "" and w.refusal(read, POLICY) == ""


def test_a_dropped_command_leaves_nothing_behind():
    w = Waiting(_Clock())
    msg = dict(DRIVE)
    w.queued(msg)
    w.forget(msg)
    assert w.idle(msg) == 0.0


def test_the_command_loop_refuses_a_stale_drive_and_runs_a_fresh_one():
    ran: list[dict] = []
    said: list = []

    def run_command(self, page, msg, epoch=None):
        ran.append(msg)

    live = double_live(said.append, body={"run_command": run_command})
    live.policy = POLICY
    clock = _Clock()
    live.waiting = Waiting(clock)
    old, new = dict(DRIVE, n=1), dict(DRIVE, n=2)
    for msg in (old, new):
        live.waiting.queued(msg)
        live.inbox.put(7, msg)
        if msg is old:
            clock.t += 13.0
    clock.t += 0.01
    live.run_queued()
    assert ran == [new]
    refused = [m for m in said if isinstance(m, dict) and m.get("type") == "refused"]
    assert len(refused) == 1 and "not run" in refused[0]["message"], said
