"""The one hold record of a bench (host/session/holding.py): one holder, gone when it stops renewing or using it, the same after a restart."""

from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
from hwc.serve.control import bench as benchctl
from host.session.holding import HOLDS
import json
import time

import pytest


from host.tools import deploygate


@pytest.fixture
def path(tmp_path):
    return tmp_path / "state" / holdrecord.FILE


def holder(path, now=None):
    record = holding.read(path, now=now)
    return record.id if record else None


def test_one_holder_and_the_refusal_says_how_to_get_it(path):
    holding.take(path, "a", "session-a", "current sweep", now=100.0)
    with pytest.raises(holdrecord.Held, match=r"held by session-a \(current sweep\).*jobdesk real --"):
        holding.take(path, "b", "session-b", "balance", now=101.0)
    assert holding.take(path, "a", "session-a", "current sweep", now=105.0).since == 100.0  # its own again: renewed
    assert holder(path, now=106.0) == "a"  # (read from the file: what a restarted hub and the flash tools see)


def test_it_ends_when_the_holder_stops_renewing_or_stops_using_it(path):
    holding.take(path, "a", "a", "w", ttl_s=15.0, idle_s=600.0, now=0.0)
    assert holding.read(path, now=14.9) and holding.read(path, now=15.1) is None
    holding.take(path, "a", "a", "w", ttl_s=15.0, idle_s=600.0, now=20.0)
    for t in range(30, 620, 10):  # renewed all along with no command since 20: the idle limit ends it
        holding.renew(path, "a", now=float(t))
    assert holding.read(path, now=621.0) is None
    with pytest.raises(holdrecord.Held, match="ran out or was let go"):
        holding.renew(path, "a", now=622.0)


def test_a_command_of_the_holder_keeps_it_and_a_planned_stop_of_the_hub_is_covered(path):
    holding.take(path, "a", "a", "w", now=0.0)
    holding.renew(path, "a", used=10.0, now=10.0)
    holding.renew(path, "a", ttl_s=600.0, now=12.0)  # before the hub is stopped to flash: nobody renews for a while
    assert holder(path, now=500.0) == "a"
    assert holding.read(path, now=10.0 + holdrecord.IDLE_S + 1) is None


def test_let_go_by_the_holder_or_taken_from_it_by_a_person(path):
    holding.take(path, "a", "a", "w")
    assert holding.release(path, "b") is False and holder(path) == "a"
    assert holding.release(path, "a") is True and holding.read(path) is None
    holding.take(path, "a", "a", "w")
    assert holding.release(path) is True


def test_an_unreadable_record_is_not_a_free_bench(path):
    path.parent.mkdir(parents=True)
    path.write_text("{")
    with pytest.raises(ValueError):
        holding.take(path, "a", "a", "w")


def test_check_lets_the_holder_and_nobody_else(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert holding.main("holding", ["check"]) == 0  # no hold: nothing is enforced
    holding.take(holding.record_path(), "a", "session-a", "flashing")
    monkeypatch.delenv(holding.env, raising=False)
    assert holding.main("holding", ["check"]) == holdrecord.REFUSED
    assert "held by session-a (flashing)" in capsys.readouterr().err
    monkeypatch.setenv(holding.env, "a")
    assert holding.main("holding", ["check"]) == 0
    assert holding.main("holding", ["show"]) == 0 and '"id"' not in capsys.readouterr().out


def test_a_live_hold_is_the_claim_that_refuses_a_real_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    holding.take(holding.record_path(), "h1", "ana", "current sweep")
    claim = benchctl.claim_info(HOLDS, None)  # no machine open, nothing driven yet: the hold alone says it
    assert claim and claim["who"] == "ana" and 0 == claim["idle_s"] < claim["ttl_s"] <= holdrecord.TTL_S
    ok, code, _ = deploygate.verdict({"energized": False, "claim": claim}, "real", None, None)
    assert (ok, code) == (False, "claimed")
    holding.release(holding.record_path())
    assert benchctl.claim_info(HOLDS, None) is None


def test_a_wall_clock_step_neither_lapses_a_live_hold_nor_revives_a_dead_one(path, monkeypatch):
    """#1129: the times are on the monotonic clock; the wall clock is only shown."""
    holding.take(path, "a", "a", "w")  # (default clocks)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3600.0)  # (NTP, or a wake: an hour forward)
    assert (hold := holding.read(path)) is not None and hold.id == "a"
    monkeypatch.setattr(time, "time", lambda: real() - 3600.0)  # (an hour back)
    assert (hold := holding.read(path)) is not None and hold.id == "a"
    holding.take(path, "a", "a", "w", ttl_s=0.01, idle_s=0.01)
    time.sleep(0.05)
    monkeypatch.setattr(
        time, "time", lambda: real() - 3600.0
    )  # (the wall clock going back does not bring a lapsed hold back)
    assert holding.read(path) is None


def test_a_record_of_another_boot_or_of_the_wall_clock_era_is_no_hold(path, monkeypatch):
    holding.take(path, "a", "a", "w", now=100.0)
    assert holding.read(path, now=101.0) is not None
    monkeypatch.setattr(
        holding, "boot_id", lambda: "another-boot"
    )  # (a reboot: the record's monotonic times mean nothing now)
    assert holding.read(path, now=101.0) is None
    monkeypatch.undo()
    old = json.loads(path.read_text())
    old.pop("boot")  # (a record an older hub wrote, with wall-clock times far in this boot's future)
    old.update(expires=1.7e9 + 15, used=1.7e9)
    path.write_text(json.dumps(old))
    assert holding.read(path) is None
    holding.take(path, "b", "b", "w")  # (and the bench is free to take, not held by it)


def test_check_refuses_a_caller_whose_hold_a_person_took_over(monkeypatch, tmp_path, capsys):
    """What works with the hub stopped (a flash) is refused too, with the bench free (#1870)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    path = holding.record_path()
    holding.take(path, "a", "session-a", "flashing")
    monkeypatch.setenv(holding.env, "a")
    holding.take_over(path, "playground")
    assert holding.main("holding", ["check"]) == holdrecord.REFUSED
    assert "taken_over: a person (playground)" in capsys.readouterr().err
    monkeypatch.setenv(holding.env, "b")
    assert holding.main("holding", ["check"]) == 0


def test_the_holds_taken_over_are_kept_newest_and_a_spoilt_list_does_not_stop_a_takeover(path):
    holding.take_over(path, "playground")  # no hold: none is over
    assert holding.taken_over(path, "h0") is None and holding.taken_over(path, None) is None
    for i in range(holdrecord.TAKEN_KEEP + 1):
        holding.take(path, f"h{i}", "a", "w")
        holding.take_over(path, "playground")
    assert holding.taken_over(path, "h0") is None and holding.taken_over(path, "h1")
    path.with_name(holdrecord.TAKEN_FILE).write_text("{")
    holding.take(path, "x", "a", "w")
    with pytest.raises(ValueError, match=holdrecord.TAKEN_FILE):  # said, once it is done
        holding.take_over(path, "playground")
    assert holding.taken_over(path, "x") and holding.read(path) is None


def test_a_person_has_the_bench_from_their_takeover_to_the_next_hold(path):
    assert not holding.person_has(path)
    holding.take(path, "a", "a", "w")
    assert not holding.person_has(path)
    holding.take_over(path, "playground")
    assert holding.person_has(path) and holding.read(path) is None and not holding.ran_out(path)
    assert holding.release(path, "a") is False and holding.person_has(path)
    holding.take(path, "b", "b", "w")
    assert not holding.person_has(path)


def test_a_hold_ran_out_when_it_is_on_record_and_not_live(path, monkeypatch):
    assert not holding.ran_out(path)
    holding.take(path, "a", "a", "w")
    assert not holding.ran_out(path)
    monkeypatch.setattr(holding, "boot_id", lambda: "another-boot")
    assert holding.ran_out(path)
    monkeypatch.undo()
    holding.renew(path, "a", ttl_s=-1.0)
    assert holding.ran_out(path)
    holding.take(path, "a", "a", "w")
    holding.release(path, "a")
    assert not holding.ran_out(path)  # let go: none is on record
