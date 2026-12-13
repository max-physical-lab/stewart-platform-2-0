"""#550's capture-format experiment (vision/avsource.py, vision/avprobe.py), what runs without a camera: the gray each pixel format gives (planes
padded to a stride, as CoreVideo holds them), the probe's phases against a fake source, camd's --capture refusals. The CoreVideo half (real
CVPixelBuffers, no camera) runs where PyObjC is installed (macOS, `uv run --with pyobjc-framework-quartz ...`), and is skipped elsewhere."""

from __future__ import annotations

import sys

import numpy as np
import pytest

from vision import avprobe, avsource, camd
from vision.source import CameraError, Grab, Source

W, H, PAD = 64, 48, 16
RNG = np.random.default_rng(550)
LUMA = RNG.integers(16, 236, (H, W), dtype=np.uint8)  # (video range: a camera's 8-bit luma)
STRETCHED = np.clip(np.round((LUMA.astype(float) - 16) * 255 / 219), 0, 255).astype(np.uint8)


def _padded(rows: np.ndarray) -> np.ndarray:
    """Rows as a buffer holds them: PAD bytes of stride past the picture."""
    return np.concatenate([rows, np.full((rows.shape[0], PAD), 77, np.uint8)], axis=1)


def _interleaved(luma_at: int) -> np.ndarray:
    a = np.full((H, 2 * W), 128, np.uint8)
    a[:, luma_at::2] = LUMA
    return _padded(a)


def _bgra() -> np.ndarray:
    a = np.full((H, W, 4), 255, np.uint8)
    a[..., :3] = LUMA[..., None]
    return _padded(a.reshape(H, 4 * W))


@pytest.mark.parametrize(
    ("name", "plane", "expect"),
    [
        ("2vuy", _interleaved(1), STRETCHED),
        ("yuvs", _interleaved(0), STRETCHED),
        ("420v", _padded(LUMA), STRETCHED),
        ("420f", _padded(LUMA), LUMA),
        ("bgra", _bgra(), LUMA),
    ],
)
def test_the_gray_of_each_pixel_format(name, plane, expect):
    g = avsource.gray_of(name, [plane], W, H)
    assert g.shape == (H, W) and g.dtype == np.uint8 and g.flags.c_contiguous
    assert np.array_equal(g, expect)


def test_the_gray_is_a_copy_the_buffer_may_be_reused_under():
    plane = _padded(LUMA)
    g = avsource.gray_of("420f", [plane], W, H)
    plane[:] = 0
    assert np.array_equal(g, LUMA)


def test_an_unknown_format_is_named():
    with pytest.raises(CameraError, match="one of 2vuy|one of bgra"):
        avsource.format_of("rgb24")


class FakeSource(Source):
    """A camera at 200 frames a second that decodes a flat image of 100 when asked."""

    info = {"size": (W, H), "fourcc": "fake", "capture": "fake"}

    def __init__(self) -> None:
        self.n = 0

    def read(self, want=lambda: True):
        import time

        time.sleep(0.005)
        self.n += 1
        return Grab(np.full((H, W), 100, np.uint8) if want() else None, 0.0, None, self.n)


def test_the_probes_idle_phase_decodes_nothing_and_the_wanted_one_decodes_at_its_rate():
    idle = avprobe.phase(FakeSource(), 0.6, wanted=False)
    assert idle["decoded"] == 0 and idle["_sum"] is None and idle["frames"] > 20
    wanted = avprobe.phase(FakeSource(), 1.0, wanted=True)
    assert 0.5 * avprobe.WANTED_HZ <= wanted["decoded"] <= 1.5 * avprobe.WANTED_HZ  # (15 a second, whatever the camera's rate)
    assert np.allclose(wanted["_sum"] / wanted["decoded"], 100.0)


def test_the_probe_compares_mean_images_in_gray_levels():
    a = np.full((H, W), 100.0)
    assert avprobe.compare(a, a) == {"mean_abs": 0.0, "p99_abs": 0.0, "bias": 0.0}
    c = avprobe.compare(a, a + 3.0)
    assert c == {"mean_abs": 3.0, "p99_abs": 3.0, "bias": 3.0}
    assert "error" in avprobe.compare(a, a[:10])


def test_the_first_camera_that_opens_is_taken():
    tried = []

    def make(i):
        tried.append(i)
        if i < 2:
            raise CameraError(f"no {i}")
        return FakeSource()

    assert isinstance(avprobe.first_camera(make), FakeSource) and tried == [0, 1, 2]
    with pytest.raises(CameraError, match="0: no 0.*3: no 3"):
        avprobe.first_camera(lambda i: (_ for _ in ()).throw(CameraError(f"no {i}")))


def test_camd_refuses_a_capture_it_does_not_know(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["camd", "--capture", "av:rgb24"])
    with pytest.raises(SystemExit) as e:
        camd.main()
    assert e.value.code == 2 and "--capture" in capsys.readouterr().err


def test_an_av_capture_without_pyobjc_says_so_not_a_crash(monkeypatch):
    avsource.frameworks.cache_clear()
    monkeypatch.setitem(sys.modules, "AVFoundation", None)  # (an import of it fails, as where PyObjC is not installed)
    with pytest.raises(CameraError, match="no 1280x960 camera.*PyObjC"):
        camd.open_camera(None, 120.0, "av:2vuy")
    avsource.frameworks.cache_clear()


def test_a_pixel_buffer_from_corevideo_gives_the_same_gray():
    """Real CVPixelBuffers (no camera): the stride CoreVideo picks and the planes' layout, per format."""
    pytest.importorskip("Quartz")
    fw = avsource.frameworks()
    quartz, coremedia = fw[2], fw[1]
    for name, make in {
        "2vuy": lambda: _interleaved(1)[:, : 2 * W],
        "yuvs": lambda: _interleaved(0)[:, : 2 * W],
        "420v": lambda: LUMA,
        "420f": lambda: LUMA,
        "bgra": lambda: _bgra()[:, : 4 * W],
    }.items():
        src = avsource.AvSource.__new__(avsource.AvSource)
        src.fmt, src.name, src._cm, src._q = avsource.format_of(name), name, coremedia, quartz
        err, buf = quartz.CVPixelBufferCreate(None, W, H, src.fmt.code, None, None)
        assert err == 0
        quartz.CVPixelBufferLockBaseAddress(buf, 0)
        if src.fmt.planes == 1:
            stride = quartz.CVPixelBufferGetBytesPerRow(buf)
            dst = np.frombuffer(quartz.CVPixelBufferGetBaseAddress(buf).as_buffer(stride * H), np.uint8).reshape(H, stride)
        else:
            stride = quartz.CVPixelBufferGetBytesPerRowOfPlane(buf, 0)
            dst = np.frombuffer(quartz.CVPixelBufferGetBaseAddressOfPlane(buf, 0).as_buffer(stride * H), np.uint8).reshape(H, stride)
        dst[:, : make().shape[1]] = make()
        quartz.CVPixelBufferUnlockBaseAddress(buf, 0)
        expect = LUMA if src.fmt.full_range else STRETCHED
        assert np.array_equal(src.gray_of_buffer(buf), expect), name
