"""host/safety/powerrules.py: one rule set for power on sim, emu and real, both rigs. Pure and fast."""

import itertools
from dataclasses import replace

import pytest

from host.safety import powerrules as R
from host.safety import powersteps as S
from host.emu.corebuild import BUILD
from hwc.motor.emu import lib as c
from host.safety.powerrules import Ctx, View
from hwc.motor.linkvocab import ACTIONS, STATES
from host.base.machines import QOK_ALL

KINDS = ("emu", "real")
GOOD = View("on", ("on",) * 6, False, QOK_ALL)


def v(**kw) -> View:
    base = dict(GOOD.__dict__)
    base.update(kw)
    return View(**base)


def code(action, view, kind="real", **kw) -> str:
    return R.verdict(action, view, Ctx(kind, **kw)).code


def test_stop_is_never_refused_here():
    for kind, st in itertools.product(KINDS, (*STATES, "unknown")):
        bad = v(state=st, pose_lost="y", qok=0, host_dead="z")
        assert R.verdict("stop", bad, Ctx(kind)).ok
        assert R.can_all(bad, Ctx(kind))["stop"]["ok"]


def test_each_rule_has_its_code():
    assert code("jump", GOOD) == "unknown_action"
    assert code("enable", v(state="off", host_dead="boom")) == "host_dead"
    assert code("enable", GOOD) == "state_not_allowed"
    assert code("enable", v(state="off", drives=("tripped",) + ("off",) * 5)) == "tripped"
    assert code("enable", v(state="off", pose_lost="folded")) == "pose_unknown"
    assert code("enable", v(state="off", qok=0x3E)) == "qok_bad"
    assert code("release", GOOD) == "ok"
    assert code("release", v(state="off")) == "state_not_allowed"
    assert code("clear", v(state="fault")) == "not_clearable"
    assert code("clear", v(state="fault", clearable=True)) == "ok"
    assert code("reboot", v(state="off")) == "needs_leg"
    assert code("reboot", v(state="off"), leg=6) == "needs_leg"
    assert code("reboot", v(state="off"), leg=2) == "ok"


def test_drives_with_no_read_refuse_enable_before_the_position_and_not_the_way_out():
    silent = (0, 1, 2, 3, 4, 5)
    assert (
        code("enable", v(state="off", qok=0, unread=silent)) == "no_motor_power"
    )  # (before the position: nothing to judge without reads)
    assert (
        code("enable", v(state="off", qok=0x3E, unread=(0,))) == "qok_bad"
    )  # (one reset drive: what to do is said, the host does not ask it by itself)
    assert code("reboot", v(state="fault", unread=silent), leg=2) == "ok"  # (the way out is not refused)


def test_a_supply_switched_off_names_the_switch_for_every_verb_and_a_release_is_nothing_to_do():
    """SIM 12-14: the page offered Release and Reboot, refused both, and called for an Enable that could not be taken."""
    dark = v(state="fault", drives=("off",) * 6, qok=0, unread=(0, 1, 2, 3, 4, 5), motor="off")
    can = R.can_all(dark, Ctx("emu"))
    assert {can[a]["code"] for a in ("enable", "release", "clear", "reboot")} == {"supply_off"} and can["reboot"][
        "legs"
    ] == []
    assert "power motor on" in str(can["enable"]["message"]) and S.next_steps(dark, Ctx("emu")) == ["power motor on"]
    assert R.check("release", dark, Ctx("emu")) is True
    fed = v(
        state="off", drives=("off",) * 6, motor="off", held="turn_doubt: continuity leg 3 k=-1"
    )  # (a board reset, its drives fed past the switch)
    assert (
        code("enable", fed) == "ok"
    )  # #1559, #1599: a turn doubt is motion-only; Enable holds each drive where it reads
    assert (
        code("release", v(state="on", motor="off")) == "ok"
    )  # (a drive still held: it is released before the switch goes on)
    assert code("clear", v(state="fault", drives=("tripped",) + ("off",) * 5, clearable=True, motor="off")) == "ok"


def test_with_the_link_down_the_switch_last_heard_says_nothing_and_a_release_is_not_called_done():
    stale = v(state="fault", drives=("off",) * 6, qok=0, motor="off", link="silent 250 ms")
    assert code("enable", stale) == code("reboot", stale, leg=1) == "link_down"
    assert (
        R.check("release", stale, Ctx("real")) is False
    )  # (it goes to the machine, whose answer is that it cannot be sent)


def test_release_is_not_guarded_on_the_pose():
    """2.0's 16:1 gearbox holds a released plate by its friction (user, 12-01): a release is taken whatever the pose, known or not, tilted
    or not, on either rig; only the state (and the firmware's at-rest rule, `moving`) refuses it."""
    for kind in KINDS:
        for bad in (v(pose_lost="folded"), v(qok=0x1F), v(state="fault", qok=0)):
            assert code("release", bad, kind) == "ok", (kind, bad)
        assert code("release", v(crank_speed=1.0), kind) == "moving"


def test_messages_keep_the_substrings_the_old_tests_match():
    def msg(a, view, **kw):
        return R.verdict(a, view, Ctx("real", **kw)).message

    assert "not while the pose is unknown" in msg("enable", v(state="off", pose_lost="folded"))
    assert "not while" in msg("enable", GOOD)
    assert "needs a leg 0-5" in msg("reboot", v(state="off"))
    with pytest.raises(ValueError, match="no drive is tripped"):
        R.check("clear", v(state="off"), Ctx("real"))
    assert set(R.WORDS) >= {
        c
        for c in (
            code(a, w, k, leg=0)
            for a in ("enable", "release", "clear", "reboot")
            for k in KINDS
            for w in (v(state="off"), v(crank_speed=1.0), GOOD)
        )
        if c != "ok"
    }


def test_a_release_with_the_drives_off_is_nothing_to_do_and_the_other_verbs_are_still_refused():
    """Idempotent release: `check` answers True (nothing to send) for it; it never turns another refusal into a go."""
    for kind in KINDS:
        assert R.check("release", v(state="off"), Ctx(kind)) is True
        assert R.check("release", GOOD, Ctx(kind)) is False
        with pytest.raises(ValueError, match="moving"):
            R.check("release", v(crank_speed=1.0), Ctx(kind))
    with pytest.raises(ValueError, match="not while"):
        R.check("enable", v(state="booting"), Ctx("real"))


def test_reboot_legs_follow_the_c_rule():
    # fw_power.c fw_reboot: off or fault, the leg's qok bit 0, its drive off and not enabled; nothing else
    view = v(state="fault", qok=0b111011, drives=("on", "off", "off", "off", "off", "off"))
    assert R.reboot_legs(view) == [2]
    assert R.reboot_legs(v(state="off", qok=0b111110, drives=("on",) + ("off",) * 5)) == []  # leg 0 held
    assert R.reboot_legs(v(state="on", qok=0)) == []
    can = R.can_all(view, Ctx("real"))["reboot"]
    assert can["ok"] and can["legs"] == [2]
    can = R.can_all(v(state="off", drives=("off",) * 6), Ctx("real"))["reboot"]
    assert not can["ok"] and can["code"] == "nothing_to_reboot" and can["legs"] == []


def test_state_sets_match_the_firmware():
    """fw_power.c answers "not while <state>" exactly where STATES refuse: the C core, forced into each state,
    every other condition left as a fresh core has it (those refuse in other words, never "not while")."""
    for state, action in itertools.product(STATES, ("enable", "release", "clear", "inject")):
        fw = c.FwC(BUILD, 0.0)
        fw.force_state(STATES.index(state))
        said = None if fw.power(0.0, ACTIONS.index(action)) else fw.err
        fw_not_while = said is not None and "not while" in said
        ours = R.verdict(action, v(state=state, clearable=True), Ctx("emu"))
        assert (not ours.ok and ours.code == "state_not_allowed") == fw_not_while, (state, action, said, ours)


def test_power_can_matches_check():
    """frame.power_can (host/session/hostframe.py) is null exactly where the verdict is ok, else its code; reboot names its legs."""
    import random

    from host.session import hostframe

    rng = random.Random(4)
    for _ in range(200):
        v = R.View(
            rng.choice(["off", "on", "stopped", "fault", "booting", "unknown"]),
            tuple(rng.choice(["on", "off", "stopped"]) for _ in range(6)),
            rng.random() < 0.3,
            rng.choice([0x3F, 0x3E, 0x1F]),
            rng.choice([None, "pose lost"]),
            crank_speed=rng.choice([None, 0.0, 1.0]),
        )
        c = R.Ctx(rng.choice(["emu", "real"]))
        enc = hostframe.power_can(R.can_all(v, c))
        for a in ("enable", "release", "clear"):
            r = R.verdict(a, v, c)
            assert (enc[a] is None) == r.ok and (r.ok or enc[a] == r.code), (a, v, c)
        assert enc["stop"] is None and (enc["reboot"] is None or isinstance(enc["reboot"], (dict, str)))
        if isinstance(enc["reboot"], dict):
            assert enc["reboot"]["legs"] == R.reboot_legs(v) != []


def test_a_continuity_hold_admits_enable_and_its_hint_is_the_motion_refusal():
    """#1599: a turn doubt is motion-only, so Enable is admitted; the hold's hint (HELD_HINTS) is what a motion refusal shows."""
    from types import SimpleNamespace

    from host.cal import zerogate
    from host.safety.powerrules import Ctx, View, can_all

    held = "turn_doubt: continuity leg 4 k=+1 Δ=22.5°"
    assert can_all(View("off", ("off",) * 6, held=held), Ctx("real"))["enable"]["ok"]
    hint = zerogate.hold_refusal(SimpleNamespace(hold_enable=held))
    assert hint is not None
    assert "leg 4" in hint and "`cal recalibrate`" in hint and "vision" not in hint
    assert can_all(View("off", ("off",) * 6), Ctx("real"))["enable"]["ok"]


def test_a_journal_hold_is_not_a_whole_turn_in_doubt():
    """#389: the journal's holds (rezero outcome unknown, a voided write) are not cleared by a re-zero: their own code and way out; a hold
    that names neither prefix is the journal's (the stricter)."""
    from host.safety.lastpose import NO_REFERENCE
    from host.safety.powerrules import WORDS, Ctx, View, can_all

    def code(held):
        return can_all(View("off", ("off",) * 6, held=held), Ctx("real"))["enable"]["code"]

    assert code("cal_pending: rezero abc outcome unknown (test)") == "cal_pending"
    assert code("something else: test") == "cal_pending"
    assert code(NO_REFERENCE) == "ok"  # #1599: a turn doubt is motion-only, Enable is admitted
    assert "turn_doubt" in WORDS and "cal_pending" in WORDS


def test_next_steps_name_the_way_back_in_order():
    """#626: a fault whose cause is gone names no verb in the report; the verbs that take now, in the order that leads back to `on`."""
    cases = {
        "on": (v(), []),  # controllable: nothing to do
        "fault, drive tripped": (
            v(state="fault", drives=("on", "on", "tripped", "on", "on", "on"), clearable=True),
            ["power clear", "power release", "power enable (once off)"],
        ),
        "fault, every drive still on (#953: resume, release is the explicit option)": (
            v(state="fault", drives=("on",) * 6),
            ["power enable", "power release"],
        ),
        "fault, a drive lost its enable": (
            v(state="fault", drives=("on", "on", "off", "on", "on", "on")),
            ["power release", "power enable (once off)"],
        ),
        "off, legs without angles": (v(state="off", drives=("off",) * 6, qok=QOK_ALL & ~0b10), ["power reboot 1"]),
        "off, all read": (v(state="off", drives=("off",) * 6), ["power enable"]),
        "stopped, all read": (v(state="stopped"), ["power enable"]),
        "stopped, a leg unread": (v(state="stopped", qok=QOK_ALL & ~0b10, unread=(1,)), ["power release"]),
        "fault, no drive reads": (
            v(state="fault", drives=("off",) * 6, unread=tuple(range(6)), qok=0),
            [*(f"power reboot {i}" for i in range(6)), "power release"],
        ),
    }
    for name, (view, steps) in cases.items():
        assert S.next_steps(view, Ctx("real")) == steps, name


def test_a_platform_still_settling_keeps_its_way_back():
    """#714: the brake's settle after a Stop refused Enable and Release as `moving`, and `next` read [] in the middle of it."""
    for state in ("stopped", "off"):
        assert S.next_steps(v(state=state, crank_speed=2 * R.REST), Ctx("emu")) == ["power enable (once at rest)"], (
            state
        )
    stuck = v(
        state="stopped", qok=0b111101, crank_speed=2 * R.REST
    )  # (Enable refused at rest too: the release is the way, once it is let go)
    assert S.next_steps(stuck, Ctx("emu")) == ["power release (once at rest)"]


def test_an_emulator_held_after_enable_can_reach_its_reset():
    held = "turn_doubt: continuity leg 1 k=+1"
    emu = Ctx("emu")
    assert S.next_steps(v(held=held), emu) == ["power release"]
    assert S.next_steps(v(held=held, crank_speed=2 * R.REST), emu) == ["power release (once at rest)"]
    assert S.next_steps(v(held=held, state="off", drives=("off",) * 6), emu) == ["sim reset"]
    assert S.next_steps(v(held=held), Ctx("real")) == []
    assert S.next_steps(v(held=held, link="lost"), emu) == []
    assert S.next_steps(v(held="cal_pending: journal"), emu) == []
    assert S.next_steps(GOOD, emu) == []


def test_whole_turns_that_cannot_be_trusted_name_the_board_re_zero():
    """#729, #2044: a turn or a zero in doubt has one way out, `cal recalibrate`, also from `on`; an emulator's camera cannot run it."""
    ctx, all_legs = Ctx("real"), ["cal recalibrate"]
    for state in ("off", "stopped"):
        assert S.next_steps(v(state=state, pose_lost="no pose", recal=()), ctx) == all_legs, state
        assert S.next_steps(v(state=state, held="turn_doubt: continuity leg 3 k=-1", recal=(3,)), ctx) == all_legs, (
            state
        )
    for state in ("on", "off", "stopped", "fault"):
        assert S.next_steps(v(state=state, doubted=True, recal=()), ctx) == all_legs, state
    assert S.next_steps(v(state="off", pose_lost="no pose", recal=()), Ctx("emu")) == ["cal vision-apply"]
    assert S.next_steps(v(state="off", pose_lost="no pose"), ctx) == []  # (no calibration file: the re-zero is refused)
    assert (
        S.next_steps(v(state="off", held="cal_pending: rev 3", recal=()), ctx) == []
    )  # (the journal's: restart the server)
    assert S.next_steps(v(state="fault", pose_lost="no pose", recal=()), ctx) == [
        "power release"
    ]  # (a re-zero is off or stopped)
    bad = v(
        state="off", drives=("off",) * 6, qok=0b111101, pose_lost="no pose", recal=()
    )  # (an angle missing is the reboot's, not a turn)
    assert S.next_steps(bad, ctx) == ["power reboot 1"]


def test_next_steps_agree_with_the_verdicts():
    """Every verb `next_steps` lists (but the marked enable) is one `verdict` lets go now."""
    for state, qok, drives in itertools.product(
        STATES, (QOK_ALL, 0b111101), (("on",) * 6, ("off",) * 6, ("tripped",) + ("on",) * 5)
    ):
        view = v(state=state, qok=qok, drives=drives, clearable="tripped" in drives)
        for step in S.next_steps(view, Ctx("real")):
            verb = step.split()[1]
            if "once off" not in step:
                assert R.verdict(verb, view, Ctx("real", leg=int(step.split()[2]) if verb == "reboot" else None)).ok, (
                    state,
                    qok,
                    drives,
                    step,
                )


def test_a_silent_drive_in_a_fault_names_the_supply_cycle():
    """#2043: a release out of this fault was refused, or faulted again; the supply off and on reaches the drive."""
    fault = v(state="fault", drives=("off",) * 6, unread=(1,), qok=QOK_ALL & ~0b10, motor="on")
    assert S.next_steps(fault, Ctx("real"), back=()) == ["power motor off"]
    assert S.next_steps(fault, Ctx("real"), back=(1,)) == ["power reboot 1", "power release"]
    assert S.next_steps(replace(fault, motor="off", drives=("off",) * 6), Ctx("real"), back=()) == ["power motor on"]


def test_a_switched_off_motor_supply_is_the_one_thing_named():
    """#681, fault matrix 12-13: with the switch off `next` offered six reboots and a release, every one refused, and never the switch."""
    unread = tuple(range(6))
    for state in ("fault", "off"):
        off = v(state=state, drives=("off",) * 6, unread=unread, qok=0, motor="off")
        assert S.next_steps(off, Ctx("real")) == ["power motor on"], state
    assert S.next_steps(v(state="off", drives=("off",) * 6, motor="on"), Ctx("real")) == ["power enable"]
    # a G474 that rebooted: the switch reads off, the drives are still fed and held, and the switch is refused until they are released
    held = v(state="fault", drives=("on",) * 6, unread=unread, qok=0, motor="off")
    assert S.next_steps(held, Ctx("real")) == ["power release"]


def test_a_wait_keeps_the_switch_in_next():
    """A hub that starts with the motor supply off waits for it (the bench's dark start): the switch is the one way out the wait does not refuse."""
    from host.served.realturn import next_commands

    waiting = {"next": []}
    assert next_commands(["power motor on"], waiting, ()) == ["power motor on"]
    assert next_commands(["power release", "power reboot 1", "power reboot 2"], waiting, (2,)) == ["power reboot 2"]


def _wait_refused(waiting, action, view, leg=None, back=None) -> str | None:
    """The hub's refusal code for `action` while `waiting` holds (refuse_while_waiting), or None."""
    from hwc.serve.refused import Refused
    from host.served.realreprobe import refuse_while_waiting

    try:
        refuse_while_waiting(waiting, action, leg=leg, back=back, reads_all=view.reads_all)
    except Refused as e:
        return e.code
    return None


def _a_wait():
    from host.served.realreprobe import Waiting

    return Waiting([2], "leg 2: no valid encoder read", None)


def test_can_all_and_next_agree_with_the_wait_refusal():
    """#1666: while a turn wait holds, frame.power_can (can_all) refuses exactly what the hub refuses (refuse_while_waiting), through the one
    predicate (powerrules.wait_refusal)."""
    waiting, real = _a_wait(), Ctx("real")
    dark_leg = v(state="off", drives=("off",) * 6, unread=(2,))  # Enable would go but for the wait
    can = R.can_all(dark_leg, real, waiting)
    assert can["enable"]["ok"] is False and can["enable"]["code"] == "no_motor_power"
    assert _wait_refused(waiting, "enable", dark_leg) == can["enable"]["code"]
    assert "not while the wait holds legs [2]" in str(can["enable"]["message"])
    assert R.can_all(dark_leg, real)["enable"]["ok"]  # (no wait: offered)

    fault = v(state="fault", clearable=True, unread=(2,))  # Clear would go but for the wait
    can = R.can_all(fault, real, waiting)
    assert can["clear"]["code"] == "no_motor_power" and _wait_refused(waiting, "clear", fault) == "no_motor_power"
    assert S.next_steps(fault, real, waiting) == ["power release"]  # (Release is never refused by the wait)

    unknown = v(state="off", drives=("off",) * 6, qok=QOK_ALL & ~0b100, unread=(2,))  # leg 2's angle unknown
    assert R.can_all(unknown, real)["reboot"]["legs"] == [2]
    for back, legs in ((None, []), ((3,), []), ((2,), [2])):
        can = R.can_all(unknown, real, waiting, back)["reboot"]
        assert can["legs"] == legs and can["ok"] is bool(legs), (back, can)
        assert (_wait_refused(waiting, "reboot", unknown, leg=2, back=back) is None) is bool(legs)
    assert R.can_all(unknown, real, waiting)["reboot"]["code"] == "no_motor_power"


def test_can_all_keeps_release_and_stop_and_names_link_and_supply_through_a_wait():
    """#1666: Release and Stop stay offered through a wait (CLAUDE.md §5); Enable with every leg reading is the wait's exemption; a link
    down or a switched-off supply is named as such, not as the wait (effective_waiting, as Session.power_rules reads it)."""
    from host.session import hostframe

    waiting, real = _a_wait(), Ctx("real")
    reading = v(state="off", drives=("off",) * 6)  # every leg reads: Enable is the wait's one exemption
    assert R.can_all(reading, real, waiting)["enable"]["ok"] and _wait_refused(waiting, "enable", reading) is None

    on = v(unread=(2,))
    can = R.can_all(on, real, waiting)
    assert can["release"]["ok"] and can["stop"]["ok"] and _wait_refused(waiting, "release", on) is None
    dark_leg = v(state="off", drives=("off",) * 6, unread=(2,))
    enc = hostframe.power_can(R.can_all(dark_leg, real, waiting))
    assert enc["enable"] == "no_motor_power" and enc["stop"] is None

    down = v(state="off", drives=("off",) * 6, unread=(2,), link="silent 250 ms")
    assert R.can_all(down, real, waiting)["enable"]["code"] == "link_down"  # (named as the link, not the wait)
    dark = v(state="off", drives=("off",) * 6, qok=0, unread=tuple(range(6)), motor="off")
    assert R.can_all(dark, real, waiting)["enable"]["code"] == "supply_off"


def _hub_refusal(waiting, action, view, leg=None, back=None) -> str | None:
    """The code Session.power_rules refuses `action` with on `view` (host/served/realsession.py: the effective wait's refusal, then the
    rules, both told which drives answer), or None: the hub sends it."""
    from hwc.serve.refused import Refused
    from host.served.realreprobe import refuse_while_waiting

    try:
        refuse_while_waiting(R.effective_waiting(view, waiting), action, leg=leg, back=back, reads_all=view.reads_all)
        R.check(action, view, Ctx("real", leg=leg, back=back))
    except Refused as e:
        return e.code
    return None


def _reboots(steps: list[str]) -> list[int]:
    return [int(s.split()[2]) for s in steps if s.startswith("power reboot ")]


def _sent(step: str) -> tuple[str, int | None]:
    """(action, leg) of a `next` power step, as the CLI sends it."""
    words = step.split()
    return words[1], int(words[2]) if words[1] == "reboot" else None


def _two_lost():
    """Legs 0 and 2 with no angle and no read, every drive off, the supply on, and the hub's turn wait on them (the drive heartbeat on)."""
    from host.served.realreprobe import Waiting

    view = v(state="off", drives=("off",) * 6, qok=QOK_ALL & ~0b101, unread=(0, 2), motor="on")
    return view, Waiting([0, 2], "no encoder read", None, True)


def _partial_returns(state: str):
    """(view, the legs with no angle, Status.back) for `state` with every drive off and the supply on: each leg valid, silent, or with no angle
    but its drive answering, all legs valid left out (3⁶ − 1 = 728 inputs)."""
    for missing in range(1, QOK_ALL + 1):
        legs = tuple(i for i in range(6) if missing >> i & 1)
        view = v(state=state, drives=("off",) * 6, qok=QOK_ALL ^ missing, unread=legs, motor="on")
        for bits in range(QOK_ALL + 1):
            if not bits & ~missing:
                yield view, legs, tuple(i for i in legs if bits >> i & 1)


@pytest.mark.parametrize("state", R.STATES["reboot"])
def test_next_names_exactly_the_reboots_the_hub_takes_as_drives_come_back(state):
    """#1855: with some of the angle-less legs answering, `next` named every angle-less leg's reboot while can_all and the hub took only the
    answering ones (602 of the 728 inputs per state at 3071d8a7c). The frame's `next` (realturn.next_commands over it), the can-list, and the
    hub's own refusal name the same legs, and with no wait the same ones again (#2026: a reboot of a drive that does not answer changes nothing);
    a G474 that does not report its drives leaves every angle-less leg to be tried; Stop is taken in every case."""
    from host.served.realreprobe import Waiting
    from host.served.realturn import next_commands

    real = Ctx("real")
    cases = 0
    disagree: list[tuple] = []
    for view, legs, back in _partial_returns(state):
        cases += 1
        waiting = Waiting(list(legs), "no encoder read", None, True)
        taken = [i for i in legs if _hub_refusal(waiting, "reboot", view, leg=i, back=back) is None]
        can = R.can_all(view, real, waiting, back)
        steps = S.next_steps(view, real, waiting, back)
        free = [i for i in legs if _hub_refusal(None, "reboot", view, leg=i, back=back) is None]
        alone = next_commands(S.next_steps(view, real, None, back), None, back)
        silent = state == "fault" and len(back) < len(legs)  # (a silent drive there is the supply's, alone: #2043)
        agree = {
            "can": can["reboot"]["legs"] == taken,
            "next": _reboots(steps) == taken,
            "frame": _reboots(next_commands(steps, {"next": []}, back)) == taken,
            "no wait": R.can_all(view, real, None, back)["reboot"]["legs"] == free == list(back)
            and (alone == ["power motor off"] if silent else _reboots(alone) == free),
            "no heartbeat": bool(back)
            or R.can_all(view, real)["reboot"]["legs"] == _reboots(S.next_steps(view, real)) == list(legs),
        }
        disagree += [(k, legs, back, can["reboot"]["legs"], steps, taken) for k, ok in agree.items() if not ok]
        assert can["stop"]["ok"] and R.verdict("stop", view, real).ok, (legs, back)
    assert cases == 3**6 - 1
    assert not disagree, (len(disagree), disagree[:3])


def test_two_legs_lost_and_one_back_names_only_that_ones_reboot():
    """#1855, the issue's case: legs 0 and 2 have no angle and only leg 2's drive answers; `next` listed `power reboot 0` first, which the
    hub refuses. Either leg answering alone, neither, and both."""
    lost, waiting = _two_lost()
    real = Ctx("real")
    assert _hub_refusal(waiting, "reboot", lost, leg=0, back=(2,)) == "no_motor_power"
    for back, steps in (
        ((2,), ["power reboot 2"]),
        ((0,), ["power reboot 0"]),
        ((), []),
        ((0, 2), ["power reboot 0", "power reboot 2"]),
    ):
        assert S.next_steps(lost, real, waiting, back) == steps, back
        assert R.can_all(lost, real, waiting, back)["reboot"]["legs"] == _reboots(steps), back


def test_a_reboot_refused_twice_over_the_same_input_is_not_named_again():
    """#1855: an operator who sent `power reboot 0` as `next` named it, was refused, and asked again over the same input met the same
    suggestion, so following `next` looped the refusal. After two refusals, with no drive newly answering, `next` names nothing the hub
    refuses; with no drive answering it names no power step at all: the hub looks again by itself (the refusal says so) and Stop is taken."""
    lost, waiting = _two_lost()
    real = Ctx("real")
    for back in ((2,), ()):
        for _ in range(2):
            assert _hub_refusal(waiting, "reboot", lost, leg=0, back=back) == "no_motor_power", back
        steps = S.next_steps(lost, real, waiting, back)
        assert "power reboot 0" not in steps, (back, steps)
        refused = [s for s in steps if _hub_refusal(waiting, _sent(s)[0], lost, leg=_sent(s)[1], back=back) is not None]
        assert refused == [], (back, steps)
    can = R.can_all(lost, real, waiting, ())
    assert S.next_steps(lost, real, waiting, ()) == []
    assert "the host looks again by itself" in str(can["reboot"]["message"]) and can["stop"]["ok"]


def test_a_silent_drives_reboot_is_refused_with_no_wait_too_and_each_other_refusal_keeps_its_own_words():
    """#2026: with no turn wait the reboot of a drive that does not answer was offered, taken and answered ok, and changed nothing. A link that is
    down, a supply switched off, a state no reboot is taken in, and a leg whose angle is known (the G474's own refusal) are said as such."""
    real, off = Ctx("real"), ("off",) * 6
    lost = v(state="off", drives=off, qok=QOK_ALL & ~0b101, unread=(0, 2), motor="on")
    no = R.verdict("reboot", lost, Ctx("real", leg=0, back=(2,)))
    assert (no.ok, no.code) == (False, "no_motor_power") and "leg 0's drive does not answer" in no.message
    assert R.verdict("reboot", lost, Ctx("real", leg=2, back=(2,))).ok
    assert S.next_steps(lost, real, None, (2,)) == ["power reboot 2"] and S.next_steps(lost, real, None, ()) == []
    can = R.can_all(lost, real, None, ())["reboot"]
    assert (can["ok"], can["code"], can["legs"]) == (False, "no_motor_power", [])
    for view, leg, code in (
        (v(state="off", drives=off, qok=QOK_ALL & ~1, unread=(0,), link="silent 250 ms"), 0, "link_down"),
        (v(state="off", drives=off, qok=0, unread=tuple(range(6)), motor="off"), 0, "supply_off"),
        (v(state="stopped", qok=QOK_ALL & ~1, unread=(0,)), 0, "state_not_allowed"),
        (lost, 1, None),
    ):
        assert _hub_refusal(None, "reboot", view, leg=leg, back=()) == code


def test_an_answering_leg_whose_drive_is_on_offers_no_reboot():
    """#1858: in a fault whose silent leg's drive came up enabled and answers, nothing is to be rebooted (fw_reboot takes a leg only with its
    drive off), yet can_all said reboot ok with no leg: under a wait it judged leg 0 as a stand-in once no leg was offered."""
    from host.served.realreprobe import Waiting

    real = Ctx("real")
    held = v(state="fault", drives=("on",) + ("off",) * 5, qok=QOK_ALL & ~1, unread=(0,), motor="on")
    waiting = Waiting([0], "no encoder read", None, True)
    can = R.can_all(held, real, waiting, (0,))["reboot"]
    assert (can["ok"], can["code"], can["legs"]) == (False, "nothing_to_reboot", []), can
    assert R.can_all(held, real)["reboot"]["code"] == "nothing_to_reboot"
    assert S.next_steps(held, real, waiting, (0,)) == ["power release"]


def _any_wait(state: str):
    """(view, waiting, Status.back) for `state` under a wait: every set of legs with no angle, every drive off or the first such leg's drive on
    (a drive that came up enabled), and every Status.back over all six legs, so a back that names a leg no reboot takes is included."""
    from host.served.realreprobe import Waiting

    for missing in range(QOK_ALL + 1):
        legs = tuple(i for i in range(6) if missing >> i & 1)
        enabled = tuple("on" if legs and i == legs[0] else "off" for i in range(6))
        for drives in dict.fromkeys((("off",) * 6, enabled)):
            view = v(state=state, drives=drives, qok=QOK_ALL ^ missing, unread=legs, motor="on")
            for bits in range(QOK_ALL + 1):
                yield (
                    view,
                    Waiting(list(legs), "no encoder read", None, True),
                    tuple(i for i in range(6) if bits >> i & 1),
                )


@pytest.mark.parametrize("state", ("off", "fault", "stopped", "on"))
def test_reboot_is_ok_only_with_a_leg_offered_each_one_the_hub_takes(state):
    """#1858: under a wait, can_all's reboot is ok exactly when it offers a leg, it offers each leg a reboot would take (reboot_legs) that the
    hub takes, `next` names the same legs, and with no leg a reboot would take the verdict is the one the same View has with no wait."""
    real = Ctx("real")
    bad: dict[str, list] = {"ok without a leg": [], "offered": [], "next": [], "nothing to take": []}
    for view, waiting, back in _any_wait(state):
        can = R.can_all(view, real, waiting, back)["reboot"]
        candidates = R.reboot_legs(view)
        taken = [i for i in candidates if _hub_refusal(waiting, "reboot", view, leg=i, back=back) is None]
        case = (view.drives, view.unread, back, can)
        if can["ok"] is not bool(can["legs"]):
            bad["ok without a leg"].append(case)
        if can["legs"] != taken:
            bad["offered"].append(case)
        if _reboots(S.next_steps(view, real, waiting, back)) != taken:
            bad["next"].append(case)
        if not candidates and can["code"] != R.can_all(view, real)["reboot"]["code"]:
            bad["nothing to take"].append(case)
    assert {k: len(x) for k, x in bad.items()} == dict.fromkeys(bad, 0), {k: x[:3] for k, x in bad.items()}


def test_the_supply_is_named_only_once_the_g474_would_take_it():
    """#865: with the switch off and a drive tripped, `next` named `power motor on`, which the G474 refuses while it holds any drive."""
    off = ("off",) * 6
    tripped = ("off", "tripped", "off", "off", "off", "off")
    for state in ("off", "fault"):
        assert S.next_steps(v(state=state, drives=tripped, clearable=True, motor="off"), Ctx("real")) == [
            "power clear"
        ], state
        assert S.next_steps(v(state=state, drives=off, motor="off"), Ctx("real")) == ["power motor on"], state


def test_an_emulator_with_a_turn_in_doubt_names_the_reset():
    """#866: no calibration file behind an emulated session, so no re-zero can be made and `next` was []."""
    doubted = v(state="off", drives=("off",) * 6, held="turn_doubt: continuity leg 1 k=+1")
    assert S.next_steps(doubted, Ctx("emu")) == ["sim reset"]
    assert S.next_steps(v(state="off", drives=("off",) * 6, pose_lost="no pose"), Ctx("emu")) == ["sim reset"]
    assert S.next_steps(doubted, Ctx("real")) == [
        "power enable"
    ]  # (no reset of the real machine; Enable is admitted, #1599)
    assert S.next_steps(v(state="off", drives=("off",) * 6, held="cal_pending: a write"), Ctx("emu")) == []


def test_enable_follows_the_motion_only_classification_of_check_enable():
    """#1599: the rules refuse Enable on the same classification as machine.check_enable (MOTION_ONLY_HOLDS, #1559). A turn doubt is
    motion-only and admitted; a calibration hold still refuses. Mutant: `_enable_no` refusing every held state (the old rule)."""
    off = {"state": "off", "drives": ("off",) * 6}
    assert code("enable", v(held="turn_doubt: continuity leg 3 k=-1", **off)) == "ok"
    assert code("enable", v(held="turn_doubt: guard trip (leg 0)", **off)) == "ok"
    assert code("enable", v(held="cal_pending: daemon calibration not confirmed", **off)) == "cal_pending"


def test_a_turn_doubt_refuses_every_move_with_its_reason_and_the_page_words():
    """#1599: Enable admitted does not lift the motion refusal. Mutant: the motion gate letting a turn doubt through (no hold refusal)."""
    from types import SimpleNamespace

    from host.cal import zerogate

    held = "turn_doubt: continuity leg 3 k=-1"
    assert zerogate.hold_refusal(SimpleNamespace(hold_enable=held)) == f"{held}; {R.HELD_HINTS['turn_doubt']}"


def test_the_no_reference_hold_is_a_motion_only_turn_doubt():
    """The no-reference hold (host/safety/lastpose.py NO_REFERENCE) is a turn_doubt: the same classification admits Enable, and motion is refused
    with the hold's reason. Explicit, so a change to the prefix rule shows here."""
    from types import SimpleNamespace

    from host.cal import zerogate
    from host.safety.lastpose import NO_REFERENCE

    off = {"state": "off", "drives": ("off",) * 6}
    assert code("enable", v(held=NO_REFERENCE, **off)) == "ok"
    refusal = zerogate.hold_refusal(SimpleNamespace(hold_enable=NO_REFERENCE))
    assert refusal == f"{NO_REFERENCE}; {R.HELD_HINTS['turn_doubt']}"
