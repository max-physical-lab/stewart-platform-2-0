"""Issue #396: a drive that goes silent right after a Release (its F3 0 sent, its replies stop) must not be read as off for ever.

The firmware's watch for this is the give-up of an unanswered read (fw_run.c: FW_NO_REPLY per request, FW_MISSES in a row faults the
leg by name), which runs in every power state, released or not. The test pins that: a drive muted just after its F3 0 faults
"legs [2]: no reply" within 3 x FW_NO_REPLY (plus one read's slot), while a drive that answers is released to off with no fault."""

import pytest

from tests.test_g474c_scenarios import run

pytestmark = pytest.mark.usefixtures("single_rate")

# 3 x FW_NO_REPLY (0.15 s, fw_cfg.h) = 0.45 s to the third give-up; the next read is asked on the slot after each give-up (<= 0.05 s
# of slack here, one FW_SETTLE). Measured on origin/main: fault at ~1.9 s with the mute at 1.4 s, i.e. 0.5 s.
DEADLINE = 0.6
RELEASE_AT, MUTE_AT = 1.3, 1.4


def test_a_drive_silent_after_its_f3_0_faults_by_name_within_the_no_reply_deadline():
    events = [(0.2, "power", "enable"), (0.45, "stream", 1), (1.2, "stream", 0), (RELEASE_AT, "power", "release")]
    w, _, seen, _ = run(events + [(MUTE_AT, "mute", 2)], MUTE_AT + DEADLINE + 0.05)
    st = w.snap()
    assert st["state"] == "fault" and "legs [2]: no reply" in st["fault"], st["fault"]
    assert not any(st["enabled"]), st["enabled"]  # its F3 0 did reach it: only its replies stopped


def test_before_the_deadline_the_silent_drive_is_not_yet_faulted():
    events = [(0.2, "power", "enable"), (0.45, "stream", 1), (1.2, "stream", 0), (RELEASE_AT, "power", "release")]
    w, _, _, _ = run(events + [(MUTE_AT, "mute", 2)], MUTE_AT + 0.25)
    assert w.snap()["state"] == "off"  # (the give-ups are counting: the fault comes at the third)


def test_a_drive_that_answers_its_release_is_off_with_no_fault():
    w, answers, _, _ = run(
        [(0.2, "power", "enable"), (0.45, "stream", 1), (1.2, "stream", 0), (RELEASE_AT, "power", "release")],
        MUTE_AT + DEADLINE + 0.05,
    )
    st = w.snap()
    assert st["state"] == "off" and st["fault"] == "" and answers[-1] == "", (st["state"], st["fault"], answers)
    assert not any(st["enabled"])
