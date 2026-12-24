"""vision/uvc.py against a fake uvc-util (a shell script holding the camera's controls in a file): the order the camera needs, the read-back refusal, the missing binary."""

from __future__ import annotations

import itertools
import logging
import stat
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from vision import remote, uvc

FAKE = """#!/bin/sh
# fake uvc-util: -V dev (-s name=value | -o name); state in $FAKE_STATE (name=value lines); FAKE_CLAMP_EXPOSURE caps the exposure
st="$FAKE_STATE"; echo "$@" >> "$st.log"
shift 2
case "$1" in
  -s) name="${2%%=*}"; val="${2#*=}"
      if [ "$name" = exposure-time-abs ] && [ "$(grep '^auto-exposure-mode=' "$st" | cut -d= -f2)" != 1 ]; then echo "stall 0xe000404f" >&2; exit 1; fi
      if [ "$name" = exposure-time-abs ] && [ -n "$FAKE_CLAMP_EXPOSURE" ] && [ "$val" -gt "$FAKE_CLAMP_EXPOSURE" ]; then val="$FAKE_CLAMP_EXPOSURE"; fi
      grep -v "^$name=" "$st" > "$st.new"; echo "$name=$val" >> "$st.new"; mv "$st.new" "$st" ;;
  -o) grep "^$2=" "$st" | cut -d= -f2 ;;
esac
"""


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    exe = tmp_path / "uvc-util"
    exe.write_text(FAKE)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    state = tmp_path / "state"
    state.write_text("auto-exposure-mode=8\nexposure-time-abs=156\ngain=10\n")
    monkeypatch.setenv("SP2_UVC_UTIL", str(exe))
    monkeypatch.setenv("FAKE_STATE", str(state))
    monkeypatch.delenv("FAKE_CLAMP_EXPOSURE", raising=False)
    return state


def test_apply_sets_manual_mode_before_the_exposure_and_reads_back(fake: Path) -> None:
    got = uvc.apply(4.0, 20)
    assert got["auto_exposure_mode"] == 1
    assert got["exposure_ms"] == 4.0
    assert got["gain"] == 20
    lines = Path(str(fake) + ".log").read_text().splitlines()
    sets = [x.split()[-1] for x in lines if " -s " in f" {x} "]
    assert sets == ["auto-exposure-mode=1", "exposure-time-abs=40", "gain=20"]


def test_a_camera_that_clamps_is_an_error(fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CLAMP_EXPOSURE", "20")
    with pytest.raises(uvc.UvcError, match="did not take the exposure"):
        uvc.apply(4.0, None)


def test_nothing_asked_and_bad_exposure_are_refused(fake: Path) -> None:
    with pytest.raises(ValueError, match="nothing asked"):
        uvc.apply(None, None)
    with pytest.raises(ValueError, match="exposure_ms"):
        uvc.apply(0.0, None)


def test_missing_binary_says_how_to_get_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SP2_UVC_UTIL", str(tmp_path / "none"))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(uvc.UvcError, match="no uvc-util"):
        uvc.read()


def test_open_source_on_macos_opens_with_none_then_sets_through_uvc(
    fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(uvc.sys, "platform", "darwin")
    seen: list[tuple[float | None, float]] = []

    def opener(exposure_ms: float | None, fps: float) -> SimpleNamespace:
        seen.append((exposure_ms, fps))
        return SimpleNamespace(info={})

    src = uvc.open_source(opener, 4.0, None, 30.0)
    assert seen == [(None, 30.0)]
    assert src.info["uvc"]["exposure_ms"] == 4.0
    assert (
        uvc.open_source(opener, None, None, 30.0).info == {}
    )  # nothing asked: the camera's own auto, nothing reported


EVEN = [8.33]  # ms from each frame to the next, over and over: 120 frames a second
BUNCHES = [
    45.0,
    0.6,
    0.6,
    0.6,
    0.6,
    8.3,
    8.3,
]  # an old 40 ms transfer in the round (REAL, 12-25: 64.0 ms a beat, frame after frame for 25 s)
UNEVEN = [8.33] * 4 + [16.7]  # every fifth frame dropped
SLOW = [11.1]  # an even stream at 90 frames a second
LATE = [8.33] * 9 + [48.0] + [8.33] * 40  # one late frame (REAL, 12-25, in a clean stream)


class Stream:
    """An opened camera whose frames come `gaps` ms apart; `log` gets what is done with it."""

    def __init__(self, gaps: list[float], log: list[str], first: int = 0) -> None:
        self.gaps, self.t, self.log = itertools.islice(itertools.cycle(gaps), first, None), 0.0, log
        self.info: dict[str, object] = {}

    def read(self, want: Callable[[], bool]) -> SimpleNamespace:
        assert not want(), "the look decodes nothing"
        if self.log[-1] != "look":
            self.log.append("look")
        self.t += next(self.gaps) / 1e3
        return SimpleNamespace(t_recv=self.t)

    def close(self) -> None:
        self.log.append("close")


def opened(
    monkeypatch: pytest.MonkeyPatch, *streams: list[float], fps: float = 120.0, first: int = 0
) -> tuple[Stream, list[str]]:
    """(the stream camd gets, what was done on the way) of a camera that gives `streams` at one opening after another."""
    log: list[str] = []
    monkeypatch.setattr(uvc.sys, "platform", "darwin")
    given = iter(streams)

    def apply(*_: object) -> dict[str, object]:
        log.append("exposure")
        return {}

    def opener(_exposure_ms: float | None, _fps: float) -> Stream:
        log.append("open")
        return Stream(next(given), log, first)

    monkeypatch.setattr(uvc, "apply", apply)
    return uvc.open_source(opener, 4.0, 160.0, fps), log


@pytest.mark.parametrize("first", range(len(BUNCHES)))
def test_a_stream_whose_frames_come_in_bunches_is_opened_again_wherever_the_beat_stands(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, first: int
) -> None:
    """#1999: the law then steers for the whole trial on a view up to 45 ms older than it should be."""
    with caplog.at_level(logging.INFO, "vision.camd"):
        src, log = opened(monkeypatch, BUNCHES, BUNCHES, EVEN, first=first)
    assert log == ["open", "exposure", "look", "close"] * 2 + ["open", "exposure", "look"]
    assert src.info["reopened"] == 2 and [r.levelname for r in caplog.records] == ["INFO"] * 2


def test_two_holes_in_the_look_are_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    late = [8.33] * 4 + [48.0] + [8.33] * 6 + [48.0] + [8.33] * 40
    assert opened(monkeypatch, late, EVEN)[0].info["reopened"] == 1


@pytest.mark.parametrize("gaps", [EVEN, UNEVEN, SLOW, LATE])
def test_an_even_stream_is_taken_at_once_a_late_frame_in_it_too(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, gaps: list[float]
) -> None:
    src, log = opened(monkeypatch, gaps)
    assert log == ["open", "exposure", "look"] and src.info["reopened"] == 0 and not caplog.records
    assert uvc.LOOK_S <= src.t < uvc.LOOK_S + 0.06


def test_a_camera_that_never_gets_even_is_used_as_it_is_and_the_log_says_so(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    src, log = opened(monkeypatch, *[BUNCHES] * 5)
    assert log.count("open") == uvc.REOPENS + 1 and log[-1] == "look" and src.info["reopened"] == uvc.REOPENS
    assert "used as it is" in caplog.text and caplog.records[-1].levelname == "WARNING"


def test_the_board_rate_is_not_looked_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its frames are 33 ms apart, and its transfers as long as the ones it starts with."""
    src, log = opened(monkeypatch, BUNCHES, fps=30.0)
    assert log == ["open", "exposure"] and "reopened" not in src.info


def test_every_reopening_fits_in_a_subscribers_wait() -> None:
    opening_s = 0.9  # (the longest of 160 on felix, from the subscription to camd's answer)
    assert (uvc.REOPENS + 1) * (opening_s + uvc.LOOK_S) < remote.SUBSCRIBE_S - 1.0


def test_open_source_elsewhere_passes_exposure_to_the_opener_and_refuses_gain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uvc.sys, "platform", "linux")
    seen: list[tuple[float | None, float]] = []

    def opener(exposure_ms: float | None, fps: float) -> SimpleNamespace:
        seen.append((exposure_ms, fps))
        return SimpleNamespace(info={})

    uvc.open_source(opener, 4.0, None, 30.0)
    assert seen == [(4.0, 30.0)]
    with pytest.raises(uvc.UvcError, match="gain"):
        uvc.open_source(opener, None, 10.0, 30.0)


def test_camd_profile_uvc_overrides_and_fallbacks() -> None:
    import argparse

    from vision.camd import profile_uvc

    base = argparse.Namespace(
        exposure_ms=4.0,
        gain=140.0,
        ball_exposure_ms=None,
        ball_gain=None,
        board_exposure_ms=None,
        board_gain=None,
    )
    assert profile_uvc(base) == ({"board": 4.0, "ball": 4.0}, {"board": 140.0, "ball": 140.0})

    split = argparse.Namespace(
        exposure_ms=4.0,
        gain=140.0,
        ball_exposure_ms=2.5,
        ball_gain=130.0,
        board_exposure_ms=8.0,
        board_gain=150.0,
    )
    assert profile_uvc(split) == ({"board": 8.0, "ball": 2.5}, {"board": 150.0, "ball": 130.0})
