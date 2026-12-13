"""The one-shot migration of the legacy `zeros` marker to the zeros state (the calibration rewrite, phase 2).

The decision is pure: from the calibration history rows and the legacy block. Trusted only when a camera still verified the marker and no
zero-changing write came after that still; every other case is doubted (MIGRATED_UNVERIFIED), and no history is doubted. Re-running it on a
file that already holds a state changes nothing."""

from __future__ import annotations

from pathlib import Path

from host.tools import zerosmigrate
from host.cal.calhist import Entry
from host.rules import zeros


def _row(rev: int, actor: str, keys: list[str], reason: str, source: str = "") -> Entry:
    return Entry(rev=rev, at="", actor=actor, reason=reason, keys=tuple(keys), sha256="", file=Path("f.json.gz"), source=source)


REZERO = _row(2005, "host:rezero", ["pending", "turns", "zero", "zeros"], "rezero legs [0, 1, 2, 5]", "manual")
VERIFIED = _row(2011, "host:zerocheck", ["zeros"], "zeros rev 2005 verified by a still", "zerocheck")
LEGACY_VERIFIED = {"rev": 2005, "checked": True, "safe": True, "by": "camera", "pose_deg": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]}


def test_a_camera_verified_marker_with_no_later_zero_write_migrates_to_trusted_at_its_rev():
    z = zerosmigrate.decide([REZERO, VERIFIED], LEGACY_VERIFIED)
    assert z == zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=2011)


def test_a_trim_after_the_verified_still_leaves_the_zeros_doubted():
    trim = _row(2012, "host:trim", ["zero", "trim_pending"], "trim the zeros")
    z = zerosmigrate.decide([REZERO, VERIFIED, trim], LEGACY_VERIFIED)
    assert z.state == zeros.DOUBTED and z.reason == zeros.MIGRATED_UNVERIFIED


def test_a_manual_rezero_after_the_verified_still_leaves_the_zeros_doubted():
    rezero = _row(2013, "host:rezero", ["pending", "turns", "zero", "zeros"], "rezero legs [3]", "manual")
    z = zerosmigrate.decide([REZERO, VERIFIED, rezero], LEGACY_VERIFIED)
    assert z.state == zeros.DOUBTED and z.reason == zeros.MIGRATED_UNVERIFIED


def test_a_restore_after_the_verified_still_leaves_the_zeros_doubted():
    restore = _row(2014, "cal:restore", ["turns", "zeros"], "restore rev 2005", "restore")
    z = zerosmigrate.decide([REZERO, VERIFIED, restore], LEGACY_VERIFIED)
    assert z.state == zeros.DOUBTED


def test_no_history_is_doubted():
    z = zerosmigrate.decide([], LEGACY_VERIFIED)
    assert z.state == zeros.DOUBTED and z.reason == zeros.MIGRATED_UNVERIFIED


def test_a_legacy_marker_that_was_never_verified_is_doubted():
    z = zerosmigrate.decide([REZERO, VERIFIED], {"rev": 2005, "checked": False, "safe": True})
    assert z.state == zeros.DOUBTED and z.reason == zeros.MIGRATED_UNVERIFIED


def test_a_file_with_no_zeros_block_is_doubted_as_never_written():
    z = zerosmigrate.decide([REZERO, VERIFIED], None)
    assert z.state == zeros.DOUBTED and z.reason == zeros.NO_ZEROS


def test_the_migrated_pose_is_kept_so_a_later_camera_still_can_be_compared_with_it():
    z = zerosmigrate.decide([REZERO], {"rev": 2005, "checked": False, "safe": False, "pose_deg": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]})
    assert z.pose_deg == (1.0, 2.0, 3.0, 4.0, 5.0, 6.0)


def test_the_migration_writes_once_and_a_second_run_changes_nothing():
    doc = {"rev": 2011, "zeros": LEGACY_VERIFIED}
    block = zerosmigrate.block_for(doc, [REZERO, VERIFIED])
    assert block == {"state": zeros.TRUSTED, "source": zeros.VISION, "rev": 2011}
    migrated = {"rev": 2011, "zeros": block}
    assert zerosmigrate.block_for(migrated, [REZERO, VERIFIED]) is None
