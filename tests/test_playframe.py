"""A recorded run as the frames the Recorder's playback feeds the page (host/served/playframe.py): the same keys as the live frame's, the run's own time,
the script's clock, the time slices, and a run played only by the hub of its kind."""

import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

from core import paths
from host.served import playframe, runbundle

N, FPS = 401, 200.0  # 2 s at 200 samples a second
LEG = [[0.0] * 6 for _ in range(6)]


def doc(name="p1", machine="emu", with_read=True, script=True):
    t = (np.arange(N) / FPS).round(5).tolist()
    ex = {"setpoint": [[0, 0, i / 100, 0, 0, 0] for i in range(N)], "setpoint_joints": [LEG] * N}
    if with_read:
        ex["read"] = [[i / 1000] * 6 for i in range(N)]
    meta = {
        "kind": "script",
        "machine": machine,
        "routine": {"name": "wob", "id": "x"},
        **({"script_t": 0.5, "script_T": 1.0} if script else {}),
    }
    return {
        "name": name,
        "t": t,
        "q": [[0.0] * 36 for _ in range(N)],
        "base": [{"pose": [0, 0, i / 100, 0, 0, 0]} for i in range(N)],
        "extra": ex,
        "meta": meta,
    }


def write(d):
    p = runbundle.doc_file(d["name"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d))


def test_a_playback_frame_has_every_key_of_a_live_frame_and_of_its_host_block():
    live = {
        "type",
        "t",
        "w",
        "q",
        "base",
        "mode",
        "paused",
        "k",
        "rt",
        "driver",
        "lease",
        "power_can",
        "machine",
        "board",
        "shadow",
        "host",
    }
    host = {
        "t",
        "mode",
        "power",
        "pose",
        "setpoint",
        "qTarget",
        "q",
        "qd",
        "unreachable",
        "lost",
        "lostCamera",
        "folded",
        "cancelled",
        "trim",
        "trimDropped",
        "resynced",
        "unposed",
        "target",
        "targetJoints",
        "move",
        "targetBy",
        "script",
        "est",
        "limit",
        "walking",
        "certifying",
        "stream",
        "link",
        "tick",
        "failed",
        "late_frames",
        "recording",
        "zeros",
    }
    f = playframe.frames(doc(), "emu", t=1.0)["frames"][0]
    assert live <= set(f) and host <= set(f["host"]) and set(f["host"]) - host == {"playback"}
    assert len(f["q"]) == 36 and f["base"]["pose"] == [0, 0, 2.0, 0, 0, 0] and f["host"]["q"] == [0.2] * 6


def test_the_frames_are_the_live_rate_in_the_runs_own_time_and_a_slice_is_a_slice():
    all_ = playframe.frames(doc(), "emu")
    assert (
        all_["T"] == 2.0
        and all_["hz"] == 30
        and len(all_["frames"]) == 61
        and all_["frames"][0]["t"] == 0
        and all_["frames"][-1]["t"] == 2.0
    )
    part = playframe.frames(doc(), "emu", t0=0.5, t1=1.0)["frames"]
    assert part[0]["t"] == 0.5 and part[-1]["t"] == 1.0 and len(part) == 16
    assert playframe.frames(doc(), "emu", t=0.7)["frames"][0]["t"] == 0.7


def test_the_playback_is_named_as_the_lists_name_the_recording():
    d = doc(name="real-3-abc-1222-090500")
    assert playframe.frames(d, "emu")["title"] == "wob"
    del d["meta"]["routine"]
    assert playframe.frames(d, "emu")["title"] == "Recording"


def test_the_script_clock_is_on_the_way_home_in_the_routine_and_at_its_end():
    by = {f["t"]: f["host"] for f in playframe.frames(doc(), "emu")["frames"]}
    assert by[0.2]["script"] == {"name": "wob", "elapsed": 0.0, "T": 1.0}  # (the way home: the host's elapsed is 0)
    assert by[1.0]["script"]["elapsed"] == 0.5 and by[2.0]["script"]["elapsed"] == 1.0
    assert by[1.0]["mode"] == "script"
    bare = playframe.frames(doc(script=False), "emu", t=1.0)["frames"][
        0
    ]  # (no routine's window: a session's frames say none)
    assert bare["host"]["script"] is None and bare["mode"] == "idle"
    assert (
        playframe.frames(doc(with_read=False), "emu", t=1.0)["frames"][0]["host"]["q"] is None
    )  # (a run exported before extra.read: not made up)


@pytest.mark.parametrize("kw", [{"t": 3.0}, {"t": -1.0}, {"t0": 1.5, "t1": 1.0}, {"t": float("nan")}])
def test_a_time_outside_the_run_is_refused(kw):
    with pytest.raises(playframe.PlayError, match="t") as e:
        playframe.frames(doc(), "emu", **kw)
    assert e.value.status == 400


def test_a_hub_plays_only_its_own_kinds_runs_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    write(doc("sim-run", "emu"))
    write(doc("real-run", "real:/dev/ttyACM0"))
    assert (
        playframe.load("sim-run", "emu")["name"] == "sim-run"
        and playframe.load("real-run", "real")["name"] == "real-run"
    )
    for name, hub in (("sim-run", "real"), ("real-run", "emu")):
        with pytest.raises(playframe.PlayError) as e:
            playframe.load(name, hub)
        assert e.value.status == 409 and e.value.code == "wrong_kind"
    with pytest.raises(playframe.PlayError) as e:
        playframe.load("none", "emu")
    assert e.value.status == 404
    with pytest.raises(playframe.PlayError) as e:
        playframe.load("../x", "emu")
    assert e.value.status == 400


def test_the_route_answers_json_and_a_refusal_with_its_code(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    write(doc("sim-run", "emu"))

    def get(name, hub, query=None):
        req = SimpleNamespace(match_info={"name": name}, query=query or {})
        return asyncio.run(playframe.handler(hub)(req))  # type: ignore[arg-type]  # the handler reads only match_info and query

    ok = get("sim-run", "emu", {"t": "1.0"})
    assert ok.status == 200 and json.loads(ok.body)["frames"][0]["t"] == 1.0
    bad = get("sim-run", "real")
    assert bad.status == 409 and json.loads(bad.body)["error"] == "wrong_kind"
    assert get("sim-run", "emu", {"t": "soon"}).status == 400
    assert paths.runs_dir().is_dir()


def test_retained_recording_reappears_on_mount_and_plays_without_copying_it_back(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from host.server import make_app

    state, disk = tmp_path / "state", tmp_path / "backup"
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    monkeypatch.setenv("SP2_BACKUP_DEST", str(disk))
    app = make_app()
    write(doc("new"))
    write(doc("old"))
    (state / "runs/index.json").write_text('[{"name":"new","label":"new"}]')

    async def check():
        async with TestClient(TestServer(app)) as client:
            (disk / "runs").mkdir(parents=True)
            old = (state / "runs/old.json").rename(disk / "runs/old.json")
            (disk / "runs/new.json").write_text('{"name":"wrong"}')
            (disk / "runs/index.json").write_text("[]")
            (disk / "tapes").mkdir()
            tape = disk / "tapes/old.tape.mcap"
            tape.write_bytes(b"raw")
            runbundle.write_manifest(tape, old, doc("old"), None)
            assert {r["name"] for r in await (await client.get("/runs/index.json")).json()} == {"old", "new"}
            assert (await (await client.get("/runs/new.json")).json())["name"] == "new"
            response = await client.get("/runs/old.json")
            assert await response.json() == doc("old")
            frames = await (await client.get("/api/runs/old/frames?t=1")).json()
            assert frames["frames"][0]["t"] == 1.0
            assert not (state / "runs/old.json").exists()
            disk.rename(tmp_path / "away")
            assert (await client.get("/runs/old.json")).status == 404
            assert [r["name"] for r in await (await client.get("/runs/index.json")).json()] == ["new"]
            (tmp_path / "away").rename(disk)
            assert (await client.get("/runs/old.json")).status == 200

    asyncio.run(check())
