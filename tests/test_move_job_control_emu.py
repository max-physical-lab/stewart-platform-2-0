"""The control of the move-job acceptance tests (tests/test_move_job_emu.py): their dispatch counter, the tap between the hub and its daemon
(tests/daemontap.py), counts each real Move once and nothing else, on a hub that has no job record yet. It holds on origin/main before the
move-job record exists, so a red acceptance test is the contract unmet, not its harness."""

from __future__ import annotations

import pytest

from host.client.api import START
from tests.jobhub import SLOW, Hub, go, page, same, under_way
from tests.realws import loaded

pytestmark = pytest.mark.slow


@pytest.fixture
def hub(tmp_path):
    h = Hub(tmp_path)
    yield h
    h.close()


def test_control_the_dispatch_counter_counts_each_real_move_once_and_nothing_else(hub: Hub) -> None:
    """Each real Move is one start at the daemon, to its target; the bring-up, status queries, reconnecting pages, a stop and restart, and a
    kill in the middle of a Move with the restart after it are none."""
    hub.start()
    hub.bring_on()
    assert hub.started() == [], f"the bring-up (power verbs, park --after) started a trajectory: {hub.taps()}"
    home, up = hub.home(), hub.above_home(5.0)
    with page(hub, "acc-control-a") as a:
        _, end, _ = go(a, home)
        assert end["outcome"] == "done", end
        assert len(hub.started()) == 1 and same(hub.sent_targets()[-1], home), hub.taps()
    for _ in range(3):
        assert hub.cli("status", who="acc-control-q")["ok"]
    hub.reconnect()
    assert len(hub.started()) == 1, f"status queries or a reconnecting page started a trajectory: {hub.taps()}"
    with page(hub, "acc-control-b") as b:
        _, end, _ = go(b, up)
        assert end["outcome"] == "done", end
    assert len(hub.started()) == 2 and same(hub.sent_targets()[-1], up), hub.taps()
    hub.stop()
    hub.start()
    hub.bring_on()
    assert len(hub.started()) == 2, f"a restarted hub started a trajectory: {hub.taps()}"
    with page(hub, "acc-control-c") as c:
        c.move(home, SLOW, timeout=loaded(START))
        hub.watch(under_way, 60.0, "the slow Move under way")
        assert len(hub.started()) == 3 and same(hub.sent_targets()[-1], home), hub.taps()
        hub.kill()
    hub.start()
    hub.bring_on()
    assert len(hub.started()) == 3, f"a hub restarted after a kill mid-Move started a trajectory: {hub.taps()}"
    with page(hub, "acc-control-d") as d:
        _, end, _ = go(d, home)
        assert end["outcome"] == "done", end
    assert len(hub.started()) == 4 and same(hub.sent_targets()[-1], home), hub.taps()
    assert len({r["tap"] for r in hub.started()}) == 3, (
        f"the starts are of the first, second and third life: {hub.started()}"
    )
