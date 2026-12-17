"""#550's capture-format experiment (vision/avsource.py, vision/avprobe.py), what runs without a camera: the gray each pixel format gives (planes
padded to a stride, as CoreVideo holds them), the probe's phases against a fake source, camd's --capture refusals. The CoreVideo half (real
CVPixelBuffers, no camera) is `python -m vision.avprobe --selftest` (PyObjC is not a declared dependency: no test of the suite imports it)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from types import SimpleNamespace

import numpy as np
import pytest

from vision import avprobe, avsource, camd, camopen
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

    def __init__(self, clock: list[float] | None = None) -> None:
        self.n, self.clock = 0, [0.0] if clock is None else clock

    def read(self, want=lambda: True):
        self.clock[0] += 0.005
        self.n += 1
        return Grab(np.full((H, W), 100, np.uint8) if want() else None, 0.0, None, self.n)


def test_the_probes_idle_phase_decodes_nothing_and_the_wanted_one_decodes_at_its_rate(monkeypatch):
    now = [0.0]  # (the camera's frames are the clock: a loaded machine counts the same)
    monkeypatch.setattr(avprobe, "time", SimpleNamespace(monotonic=lambda: now[0], process_time=lambda: 0.0))
    idle = avprobe.phase(FakeSource(now), 0.6, wanted=False)
    assert idle["decoded"] == 0 and idle["_sum"] is None and idle["frames"] == pytest.approx(120, abs=1)
    wanted = avprobe.phase(FakeSource(now), 1.0, wanted=True)
    assert (
        0.5 * avprobe.WANTED_HZ <= wanted["decoded"] <= 1.5 * avprobe.WANTED_HZ
    )  # (15 a second, whatever the camera's rate)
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


class Range:
    def __init__(self, lo: float, hi: float) -> None:
        self.lo, self.hi = lo, hi

    def minFrameRate(self):
        return self.lo

    def maxFrameRate(self):
        return self.hi

    def minFrameDuration(self):
        return ("the device's own", self.hi)


class Mode:
    def __init__(self, *ranges: Range) -> None:
        self.ranges = ranges

    def videoSupportedFrameRateRanges(self):
        return self.ranges


class Media:
    @staticmethod
    def CMTimeMake(value, scale):
        return ("made", value, scale)


@pytest.mark.parametrize("fps", [30.0, 120.0])
def test_a_range_that_ends_at_the_rate_gives_the_devices_own_duration(fps):
    mode = Mode(
        Range(30.00003, 30.00003), Range(120.00048, 120.00048)
    )  # (felix's camera: discrete rates, and no 1/120)
    assert avsource.frame_duration(mode, fps, Media) == ("the device's own", pytest.approx(fps, abs=0.001))


def test_a_rate_inside_a_wide_range_is_made_and_one_outside_every_range_is_named():
    assert avsource.frame_duration(Mode(Range(1.0, 60.0)), 30.0, Media) == ("made", 1, 30)
    with pytest.raises(CameraError, match="no 60 fps.*30, 120"):
        avsource.frame_duration(Mode(Range(30.0, 30.0), Range(120.0, 120.0)), 60.0, Media)


def test_one_path_the_device_refuses_does_not_end_the_probe(monkeypatch, capsys):
    def probe(path, seconds, fps):
        if path == "bgra":
            raise ValueError("NSInvalidArgumentException")
        raise CameraError("not there")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(avprobe.camowner, "refuse_if_owned", lambda *a: None)
    monkeypatch.setattr(avprobe, "probe", probe)
    monkeypatch.setattr(avprobe, "PAUSE_S", 0.0)
    assert avprobe.main(["--formats", "bgra,2vuy"]) == 1
    out = capsys.readouterr().out
    assert "NSInvalidArgumentException" in out and "2vuy   ERROR not there" in out


def test_camd_refuses_a_capture_it_does_not_know(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["camd", "--capture", "av:rgb24"])
    with pytest.raises(SystemExit) as e:
        camd.main()
    assert e.value.code == 2 and "--capture" in capsys.readouterr().err


def test_an_av_capture_without_pyobjc_says_so_not_a_crash(monkeypatch):
    avsource.frameworks.cache_clear()
    monkeypatch.setitem(sys.modules, "AVFoundation", None)  # (an import of it fails, as where PyObjC is not installed)
    with pytest.raises(CameraError, match="no 1280x960 camera.*PyObjC"):
        camopen.open_camera(None, 120.0, "av:2vuy")
    avsource.frameworks.cache_clear()


class MacCamera:
    """The five frameworks AvSource opens through, as macOS behaves at the two points #1094 and its fix turn on: `setSessionPreset:` refuses
    InputPriority, and a session started while the device is unlocked puts its own preset's mode (1920x1080) over the one set."""

    def __init__(self, delivers: tuple[int, int] | None = None) -> None:
        self.calls: list[str] = []
        self.delivers, self.locked, self.size = delivers, False, (1920, 1080)
        self.sink: Callable[[tuple[int, int]], None] = lambda _: None
        mode = SimpleNamespace(
            formatDescription=lambda: (1280, 960), videoSupportedFrameRateRanges=lambda: (Range(120.0, 120.0),)
        )

        def lock(_):
            self.locked = True
            self.calls.append("lock")
            return True, None

        def unlock():
            self.locked = False
            self.calls.append("unlock")

        def set_format(f):
            self.size = f.formatDescription()
            self.calls.append("format")

        def add_input(_):
            self.size = (1920, 1080)  # (the session sets its own mode on a device it takes in)
            self.calls.append("addInput")

        def refuse_preset(_):
            raise ValueError(
                "NSInvalidArgumentException - AVCaptureSessionPresetInputPriority is not a supported preset"
            )

        def start():
            self.calls.append("start")
            if not self.locked:
                self.size = (1920, 1080)
            self.sink(self.delivers or self.size)

        device = SimpleNamespace(
            formats=lambda: [mode],
            lockForConfiguration_=lock,
            unlockForConfiguration=unlock,
            setActiveFormat_=set_format,
            setActiveVideoMinFrameDuration_=lambda _: None,
            setActiveVideoMaxFrameDuration_=lambda _: None,
        )
        capture = SimpleNamespace(
            setSessionPreset_=refuse_preset,
            beginConfiguration=lambda: None,
            commitConfiguration=lambda: None,
            canAddInput_=lambda _: True,
            canAddOutput_=lambda _: True,
            addInput_=add_input,
            addOutput_=lambda _: None,
            startRunning=start,
            stopRunning=lambda: self.calls.append("stop"),
        )
        output = SimpleNamespace(
            setAlwaysDiscardsLateVideoFrames_=lambda _: None,
            setVideoSettings_=lambda _: None,
            setSampleBufferDelegate_queue_=lambda d, q: setattr(self, "sink", d.sink),
        )

        def made(thing):
            return SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: thing))

        av = SimpleNamespace(
            AVMediaTypeVideo="vide",
            AVCaptureSessionPresetInputPriority="InputPriority",
            AVCaptureDevice=SimpleNamespace(devicesWithMediaType_=lambda _: [device]),
            AVCaptureSession=made(capture),
            AVCaptureDeviceInput=SimpleNamespace(deviceInputWithDevice_error_=lambda d, e: (object(), None)),
            AVCaptureVideoDataOutput=made(output),
        )
        media = SimpleNamespace(
            CMVideoFormatDescriptionGetDimensions=lambda d: SimpleNamespace(width=d[0], height=d[1]),
            CMFormatDescriptionGetMediaSubType=lambda d: int.from_bytes(b"dmb1", "big"),
            CMSampleBufferGetPresentationTimeStamp=lambda s: SimpleNamespace(value=1, timescale=1),
            CMSampleBufferGetImageBuffer=lambda s: s,
        )
        quartz = SimpleNamespace(
            kCVPixelBufferPixelFormatTypeKey="fmt",
            CVPixelBufferGetWidth=lambda b: b[0],
            CVPixelBufferGetHeight=lambda b: b[1],
        )
        self.frameworks = (av, media, quartz, SimpleNamespace(dispatch_queue_create=lambda *a: None), None)

    def install(self, monkeypatch) -> None:
        delegate = SimpleNamespace(alloc=lambda: SimpleNamespace(initWithSink_=lambda sink: SimpleNamespace(sink=sink)))
        monkeypatch.setattr(avsource, "frameworks", lambda: self.frameworks)
        monkeypatch.setattr(avsource, "delegate_class", lambda: delegate)


def test_the_mode_is_set_with_the_input_in_and_held_locked_until_the_session_runs(monkeypatch):
    """#1094 (felix): all five AVFoundation paths died at `setSessionPreset(InputPriority)`; only cv2 was measured."""
    mac = MacCamera()
    mac.install(monkeypatch)
    src = avsource.AvSource(0, pixel_format="2vuy")
    assert src.info["size"] == (1280, 960)
    assert mac.calls == ["addInput", "lock", "format", "start", "unlock"]


def test_a_camera_that_delivers_another_size_is_refused_not_measured(monkeypatch):
    mac = MacCamera(delivers=(1920, 1080))
    mac.install(monkeypatch)
    with pytest.raises(CameraError, match="delivers 1920x1080, not the 1280x960"):
        avsource.AvSource(0, pixel_format="420v")
    assert mac.calls[-1] == "stop"


class BgrSource(FakeSource):
    """cv2's frames: three channels, as UsbSource gives them."""

    def read(self, want=lambda: True):
        g = super().read(want)
        return Grab(None if g.image is None else np.dstack([g.image] * 3), 0.0, None, g.index)


def test_the_reference_of_bgr_frames_is_compared_in_gray(monkeypatch):
    """#550 on felix: every AV path said `size (960, 1280) against (960, 1280, 3)` and the table printed 0.000 for it."""
    now = [0.0]
    monkeypatch.setattr(avprobe, "time", SimpleNamespace(monotonic=lambda: now[0], process_time=lambda: 0.0))
    bgr, gray = (avprobe.phase(src(now), 0.5, wanted=True) for src in (BgrSource, FakeSource))
    assert bgr["_sum"].shape == gray["_sum"].shape == (H, W)
    assert avprobe.compare(bgr["_sum"] / bgr["decoded"], gray["_sum"] / gray["decoded"])["mean_abs"] == 0.0


def test_the_probes_table_says_why_there_are_no_comparison_numbers_rather_than_zeros():
    assert "size" in avprobe.against_first({"vs_first": {"error": "size (48, 64) against (48, 64, 3)"}})
    assert "0.000" not in avprobe.against_first({})
    said = avprobe.against_first({"vs_first": {"mean_abs": 1.5, "p99_abs": 4.0, "bias": -0.25}})
    assert said.split() == ["1.500", "4.000", "-0.250"]


def test_read_hands_the_presentation_stamp_on_as_the_capture_and_never_one_after_the_arrival():
    """The sample buffer's presentation time is the driver's capture stamp on the host clock: used as it is (no offset, so the age from
    it is never an underestimate), and not kept when it is after the frame's arrival (another clock: no stamp). Without PyObjC: the
    instance is built past __init__, which is the only part that loads it (#1272's camd frame age)."""
    import threading

    s = object.__new__(avsource.AvSource)
    s.cv, s.closed, s.seq, s.read_seq, s.index = threading.Condition(), False, 1, 0, 0
    s.info = {"source": "test"}
    s.slot = ("sample", 10.0, 9.95)
    g = s.read(lambda: False)  # want() False: no image is converted; only the stamps are under test
    assert g is not None
    assert (g.t_recv, g.t_capture, g.index) == (10.0, 9.95, 0)
    s.seq, s.slot = 2, ("sample", 10.0, 10.5)
    later = s.read(lambda: False)
    assert later is not None
    assert later.t_capture is None
