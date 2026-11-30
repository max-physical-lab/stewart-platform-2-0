"""`--camera` on the live host (host/live.py `Live.camera`, host/server.py): sim is the simulated sensor and a short session
is what it was before the option existed (the A/B digest vision/simhash.py: docs/hardware/camera.md has base and branch);
video: feeds the host a recorded clip through the same Runner/Host path, the filters unchanged."""

from itertools import pairwise
import pytest

from balance.sensor import Frame, Sensor
from host.live import Live
from tests.session import drive
from tests.test_vision_sensor import cam, clip  # noqa: F401  (fixtures)
from vision import simhash
from vision.sensor import VisionSensor


def test_sim_is_the_default_and_never_reaches_the_camera_code(rig_json, monkeypatch):
    """What the test can pin: the simulated session builds no real camera (the A/B against the commit before the option is
    vision/simhash.py's, same machine: a digest recorded in a test would be a golden for every unrelated sim change)."""
    def boom(*a, **k):
        raise AssertionError("a simulated session built a real camera")
    monkeypatch.setattr("host.live.camera_sensor", boom)
    assert Live.camera == "sim"
    a, na = simhash.digest()
    b, nb = simhash.digest(camera="sim")
    assert (a, na) == (b, nb) and na > 100
    live = Live(rig_json, lambda m: None, powered=True, seed=0)
    try:
        assert type(live.sensor) is Sensor
    finally:
        live.stop()


def test_a_recorded_video_reaches_the_hosts_modes_as_frames(rig_json, clip):  # noqa: F811
    class VideoLive(Live):
        camera = f"video:{clip[0]}"

    live = VideoLive(rig_json, lambda m: None, powered=True, seed=0)
    got: list[Frame] = []
    real = live.host.frame
    live.host.frame = lambda f: (got.append(f), real(f))[1]  # type: ignore[method-assign]
    try:
        assert isinstance(live.sensor, VisionSensor)
        live._apply({"type": "mode", "mode": "balance"})
        for _ in range(60):  # 12 frames at 120 Hz = 0.1 s of file; the session's clock paces them
            drive(live, 0.05)
            if len(got) >= 12:
                break
        assert len(got) == 12
        assert all(type(f) is Frame and f.px is not None and f.d_px is not None for f in got)
        assert all(b.t > a.t and b.ready >= b.t for a, b in pairwise(got))
    finally:
        live.stop()


def test_the_servers_camera_option_is_taken_out_of_argv_and_checked(monkeypatch):
    monkeypatch.setattr(Live, "camera", "sim")
    argv = ["server", "--camera", "usb:1", "8800"]
    Live.pick_camera(argv)
    assert Live.camera == "usb:1" and argv == ["server", "8800"]
    with pytest.raises(ValueError, match="sim \\| usb"):
        Live.pick_camera(["server", "--camera", "webcam"])


def test_camd_is_a_socket_and_a_bare_camera_option_needs_a_value(monkeypatch):
    from vision import cli

    assert cli.parse("camd") == ("camd", "") and cli.parse("camd:/tmp/x.sock") == ("camd", "/tmp/x.sock")
    with pytest.raises(ValueError, match="camd"):
        cli.parse("camx")
    monkeypatch.setattr(Live, "camera", "sim")
    with pytest.raises(SystemExit, match="needs a value"):
        Live.pick_camera(["server", "--camera"])
    argv = ["server", "--camera", "camd:/tmp/x.sock", "8800"]
    Live.pick_camera(argv)
    assert Live.camera == "camd:/tmp/x.sock" and argv == ["server", "8800"]


def test_a_session_on_a_real_camera_is_not_kept_across_restarts(rig_json, clip, tmp_path):  # noqa: F811
    """The camera's thread and device are not state a snapshot (cloudpickle) can write: keep() drops the older file and
    does not raise at the server's shutdown (host/server.py close)."""
    from host import snapshot

    class VideoLive(Live):
        camera = f"video:{clip[0]}"

    live = VideoLive(rig_json, lambda m: None, powered=True, seed=0)
    path = tmp_path / "live.snapshot"
    path.write_bytes(b"a snapshot of a simulated session")
    try:
        snapshot.keep(live, path)
    finally:
        live.stop()
    assert not path.exists()
