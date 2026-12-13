"""The TARGET gap /api/deploy serves and jobdesk admits felix's other work by (host/link/targetgap.py)."""

from __future__ import annotations

from host.link.targetgap import WINDOW_S, TargetGap


def test_only_gaps_between_targets_written_with_the_drives_on_count():
    g = TargetGap()
    g.note(100.0, False)
    g.note(103.0, False)  # three seconds with the drives off: nothing is owed
    g.note(110.0, True)
    g.note(110.2, True)
    assert g.ms(110.2, True) == 200.0
    g.note(110.3, False)
    g.note(115.0, True)  # on again: the off time is not a gap
    assert g.ms(115.0, True) == 200.0


def test_a_gap_still_open_counts_while_the_link_stands_and_an_old_one_is_forgotten():
    g = TargetGap()
    g.note(100.0, True)
    assert g.ms(100.5, True) == 500.0 and g.ms(100.5, False) == 0.0
    g.note(100.4, True)
    g.note(100.4 + WINDOW_S + 2, False)
    assert g.ms(100.4 + WINDOW_S + 2, True) == 0.0
