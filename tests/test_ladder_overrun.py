"""The trial's `overrun` check (host/safety/ladder.py OVERRUN_MAX, #606): its ceiling is the one derivation, and the verb table's words say the same number."""

from host.contract import verbs, verbtable
from host.safety import ladder

REAL_RUNS = (
    0.00487,
    0.00458,
    0.00605,
    0.00586,
)  # the four REAL balance runs on felix (bench/results/2026-12-12-balance-first, tapes bal-1213a/b): the healthy floor


def _summary(overrun: float) -> ladder.Summary:
    return {
        "ended": "done", "secs": 30.0, "dev_mm": 0.5, "roll_deg": 0.1, "pitch_deg": 0.1,
        "overrun": overrun, "lost": False, "seen_frac": 1.0, "lost_resets": 0, "held_s": 5.0,
    }  # fmt: skip


def _overrun_ok(overrun: float) -> bool:
    return next(c for c in ladder.s1_checks(_summary(overrun)) if c.name == "overrun").ok


def test_every_healthy_real_run_passes_and_a_loop_twice_as_late_fails():
    assert all(_overrun_ok(r) for r in REAL_RUNS)
    assert _overrun_ok(ladder.OVERRUN_MAX) and not _overrun_ok(2 * ladder.OVERRUN_MAX)


def test_the_ceiling_is_the_floors_mean_plus_three_sd():
    n = len(REAL_RUNS)
    mean = sum(REAL_RUNS) / n
    sd = (sum((r - mean) ** 2 for r in REAL_RUNS) / (n - 1)) ** 0.5
    assert abs(ladder.OVERRUN_MAX - (mean + 3 * sd)) < 0.0001


def test_the_verb_tables_words_name_the_same_ceiling():
    assert (
        verbtable.BALANCE_OVERRUN_PCT == ladder.OVERRUN_MAX * 100
        and verbtable.EMU_LATE_PCT == ladder.EMU_LATE_MAX * 100
    )


def test_run_help_names_the_tracking_limits():
    run = next(v for v in verbs.rows() if (v.type, v.action) == ("script", None))
    assert (
        f"{ladder.OVERRUN_MAX * 100:g} % of host ticks are late or skipped" in run.summary
        and f"(emulator {ladder.EMU_LATE_MAX * 100:g} %)" in run.summary
        and "checks and `ok` are judged independently" in run.summary
    )


def test_a_loaded_computers_note_says_only_the_tracking_numbers_are_in_doubt():
    """#1211: a trial that passed every check said "run it again": two ceilings, and the note did not say which the trial stands on."""
    why = ladder.loop_health({"ticks": 8000, "overruns": 23, "skipped": 0}, "emu-plate")["loop"]["why"]
    assert "Only the tracking numbers are in doubt" in why and "run it again under another name" in why
