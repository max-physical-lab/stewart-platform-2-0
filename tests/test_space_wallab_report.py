"""space/wallab.py report(): an item is identical only when every round's digests and check counts agree on
both sides (the attestation CLAUDE.md rule 8 asks of a behaviour-preserving rewrite)."""

from space.wallab import report

A = {"digest": "a", "checks": 3, "cpu": 1.0}


def _got(b_rounds):
    """ray0 over six rounds: side A always digests 'a' in 3 checks; side B's round r is b_rounds[r]."""
    return {"ray0": [[dict(A), dict(b)] for b in b_rounds]}


def test_equal_digests_and_checks_are_identical():
    out = report(_got([{"digest": "a", "checks": 3, "cpu": 1.1}] * 6))
    assert out["ray0"]["identical"] is True
    assert out["total"]["identical"] is True


def test_one_differing_digest_is_not_identical():
    rounds = [{"digest": "a", "checks": 3, "cpu": 1.1}] * 5 + [{"digest": "b", "checks": 3, "cpu": 1.1}]
    out = report(_got(rounds))
    assert out["ray0"]["identical"] is False
    assert out["total"]["identical"] is False


def test_differing_check_counts_are_not_identical():
    out = report(_got([{"digest": "a", "checks": 4, "cpu": 1.1}] * 6))
    assert out["ray0"]["identical"] is False
    assert out["total"]["identical"] is False
