"""vision/uvc.py against a fake uvc-util (a shell script holding the camera's controls in a file): the order the camera needs, the read-back refusal, the missing binary."""

from __future__ import annotations

import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from vision import uvc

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

    src = uvc.open_source(opener, 4.0, None, 118.0)
    assert seen == [(None, 118.0)]
    assert src.info["uvc"]["exposure_ms"] == 4.0
    assert (
        uvc.open_source(opener, None, None, 30.0).info == {}
    )  # nothing asked: the camera's own auto, nothing reported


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
