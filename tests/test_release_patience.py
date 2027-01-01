"""Session.drive_power's release asks again while a moment lifts the refusal (#851): the stop's deceleration (the rules' `moving`) or a leg's
old read (the machine's own refusal); a state's refusal or any other rule is raised at once; the patience bounds it. A stub session with a
link clock that only counts (no emulator: the retry loop is what is tested)."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from hwc.serve.refused import Refused
from host.contract.verbtable import VERBS as verbs
from host.safety.powerrules import Ctx, View, check
from host.served.realsession import RELEASE_ASK_S, RELEASE_PATIENCE_S, Session


def make(rules_say=(), machine_says=(), nothing_to_do=False):
    """A session whose rules refuse with the exceptions of `rules_say` (one per ask, then pass) and whose machine does with `machine_says`."""
    log = SimpleNamespace(asks=[], waited=0.0, sent=0)
    t = {"now": 0.0}
    rules, machine = list(rules_say), list(machine_says)

    def power_rules(action, leg=None):
        log.asks.append(action)
        if rules:
            raise rules.pop(0)
        return nothing_to_do

    def send_power(action, leg=None, by=None):
        log.sent += 1
        if machine:
            raise machine.pop(0)

    def sleep(dt):
        t["now"] += dt
        log.waited += dt

    s = SimpleNamespace(
        clock=SimpleNamespace(now=lambda: t["now"], sleep=sleep),
        power_rules=power_rules,
        send_power=send_power,
        _power_row=lambda *_a: None,
    )
    return cast(Any, s), log


def drive(s, patience=RELEASE_PATIENCE_S, action="release"):
    return Session.drive_power(s, action, None, patience)


def test_a_release_the_platform_still_settles_under_is_asked_again():
    s, log = make(rules_say=[Refused("m", code="moving")] * 2)
    drive(s)
    assert len(log.asks) == 3 and log.sent == 1 and log.waited == pytest.approx(2 * RELEASE_ASK_S)


def test_a_release_the_machine_refuses_for_an_old_read_is_asked_again():
    s, log = make(machine_says=[ValueError("release: refused (a leg's read is old)")])
    drive(s)
    assert len(log.asks) == 2 and log.sent == 2


def test_the_patience_bounds_the_asks_and_the_last_refusal_is_raised():
    s, log = make(rules_say=[Refused("still moving", code="moving")] * 99)
    with pytest.raises(Refused, match="still moving"):
        drive(s, patience=0.5)
    assert log.sent == 0 and 2 <= len(log.asks) <= 4 and log.waited <= 0.5 + RELEASE_ASK_S


def test_a_release_with_the_drives_off_already_is_a_success_that_sends_nothing():
    """Idempotent: a recovery path that releases blind must not get stuck on `not while off` (the rules' answer: nothing to do)."""
    s, log = make(nothing_to_do=True)
    drive(s)
    assert len(log.asks) == 1 and log.sent == 0 and log.waited == 0


def test_no_verb_summary_says_a_release_while_off_is_refused():
    """The summaries reach agents through hello.verbs (#1872): one that promises the refusal makes the success read as a broken contract."""
    assert check("release", View("off"), Ctx("real")) is True  # (nothing to do: the host answers a success)
    assert [v.name for v in verbs.rows() if "not while off" in v.summary] == []


def test_a_release_the_machine_finds_off_where_the_rules_saw_the_drives_on_is_a_success():
    s, log = make(machine_says=[ValueError("release: not while off")])
    drive(s)
    assert len(log.asks) == 1 and log.sent == 1 and log.waited == 0  # (no second ask: it is done)


def test_a_release_with_the_drives_still_on_that_the_machine_refuses_is_a_failure():
    s, log = make(machine_says=[ValueError("release: the drives would not let go")] * 99)
    with pytest.raises(ValueError, match="would not let go"):
        drive(s, patience=0.5)
    assert log.sent >= 2


def test_a_refusal_that_names_another_state_is_raised_at_once():
    s, log = make(machine_says=[ValueError("release: not while booting")])
    with pytest.raises(ValueError, match="not while booting"):
        drive(s)
    assert len(log.asks) == 1 and log.waited == 0


def test_a_rule_that_a_moment_does_not_lift_is_raised_at_once():
    s, log = make(rules_say=[Refused("no", code="link_down")])
    with pytest.raises(Refused):
        drive(s)
    assert len(log.asks) == 1 and log.waited == 0


@pytest.mark.parametrize("action", ["enable", "clear", "reboot"])
def test_only_a_release_is_asked_again(action):
    s, log = make(rules_say=[Refused("moving", code="moving")])
    with pytest.raises(Refused):
        drive(s, action=action)
    assert len(log.asks) == 1
