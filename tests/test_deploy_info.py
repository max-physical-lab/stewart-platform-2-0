"""GET /api/deploy (host/tools/deployinfo.py, sp2.deploy/1): which service, commit, machine and state dir answer; guarded like every route."""

import asyncio
import subprocess
import time
from types import SimpleNamespace

import psutil
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from host.tools import deployinfo, footprint
from source import provenance
from host.session import holding, machsel
from host.server import make_app


@pytest.mark.parametrize(
    ("text", "sha", "dirty"),
    [
        ("archive/rl-round1/main-docs-742-g3ba6e4174bd5", "3ba6e4174bd5", False),
        ("archive/rl-round1/main-docs-742-g3ba6e4174bd5-dirty", "3ba6e4174bd5", True),
        ("3ba6e4174bd5", "3ba6e4174bd5", False),
        ("3ba6e4174bd5-dirty", "3ba6e4174bd5", True),
        (None, None, False),
    ],
)
def test_sha_parsed_from_describe(text, sha, dirty):
    assert provenance.parse_describe(text) == (sha, dirty)


def test_the_served_sha_and_camds_are_one_parse():
    """#465: /api/deploy (hwc) and camd's /status (source.provenance) read `git describe` through one function, and both answer the staged sha."""
    from hwc.ops import describe
    from hwc.serve import deployinfo as hwc_deployinfo

    assert provenance.parse_describe is describe.parse_describe is hwc_deployinfo.parse_describe
    got = describe.parse_describe(provenance.commit())[0]
    assert (
        got is None
        or got
        == subprocess.run(
            ["git", "-C", str(provenance.ROOT), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
    )


@pytest.mark.parametrize("rig", [{}, {"bodies": [], "legs": [], "platform": {"ids": [], "home": {}}, "frame": []}, []])
def test_a_rig_an_older_build_wrote_is_stale_not_a_crash(monkeypatch, rig):
    """The products in a checkout outlive a change to their keys (#696 renamed `platform.home`): the state page, and the lint test that runs
    the judge, still answer. An old rig with only `home` raises zero_placement_of's RuntimeError (#810): caught, not a 500."""
    monkeypatch.setattr(deployinfo, "rig_of", lambda: rig)
    assert deployinfo.assets()["robot_hash"] is None


def test_api_deploy_sim_has_no_power(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_SERVICE", "sim")

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/api/deploy")
            assert r.status == 200
            d = await r.json()
            assert (
                d["schema"] == "sp2.deploy/1" and d["service"] == "sim" and "power" not in d and "claim" not in d
            )  # (nobody drove it yet)
            assert d["machine"] == {"kind": "emu", "device": None, "rig": "platform"} and d["calibration"] is None
            assert d["state_dir"] == str(tmp_path) and d["uptime_s"] >= 0
            assert d["sha"] is None or (len(d["sha"]) == 12 and d["sha"] in d["git"])
            assert isinstance(d["assets"]["stale"], list)

    asyncio.run(go())


def test_api_deploy_is_access_guarded():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/api/deploy", headers={"Host": f"rebound.example:{c.port}"})
            assert r.status == 403
            r = await c.get("/api/deploy", headers={"Origin": "http://evil.example"})
            assert r.status == 403

    asyncio.run(go())


class _Status:
    state, drives = "off", ("off",) * 6


class _Live:
    class session:  # stands in for a RealLive's session
        @staticmethod
        def status():
            return _Status()


def test_power_read_from_a_real_session_only():
    assert deployinfo.power_info(None) is None and deployinfo.power_info(SimpleNamespace(session=None)) is None
    assert deployinfo.power_info(_Live()) == {"state": "off", "drives": ["off"] * 6}


@pytest.mark.parametrize(
    ("state", "drives", "energized"),
    [
        ("off", ["off"] * 6, False),
        ("fault", ["off"] * 6, False),  # a fault with every drive off holds no power
        ("fault", ["off", "tripped", "off", "off", "off", "off"], True),  # a tripped leg counts as running (fw_power.c)
        ("on", ["off"] * 6, True),  # the state wins over the drives
        ("stopped", ["off"] * 6, True),  # a stopped crank still holds power
        ("enabling", ["off"] * 6, True),
        ("off", ["off", "on", "off", "off", "off", "off"], True),  # a drive on wins over the state
        ("booting", ["off"] * 6, True),  # not known to be off: energized
    ],
)
def test_the_one_energized_predicate(state, drives, energized):
    assert deployinfo.energized(state, drives) is energized


def test_real_calibration_fact(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)
    assert deployinfo.calibration(machsel.parse("emu")) is None
    assert deployinfo.calibration(machsel.parse("real:/dev/x")) == {
        "path": str(tmp_path / "calibration.json"),
        "sha256": None,
        "rev": None,
    }
    (tmp_path / "calibration.json").write_text('{"rev": 7}')
    c = deployinfo.calibration(machsel.parse("real:/dev/x"))
    assert c is not None and c["rev"] == 7 and len(c["sha256"]) == 64


@pytest.mark.slow
def test_api_deploy_emu_reports_power_off():
    """The emulated machine boots cold: /api/deploy says its drives are off (deploy/deploy-felix.sh's real gate reads this)."""
    from tests.realws import emu_server, run, until  # the emulator's harness

    async def go():
        async with emu_server() as (c, hub, _live):
            await until(lambda: hub.live is not None, 60)
            await until(
                lambda: hub.live.snapshot()[0].machine.stats.get("jitter_max_ms") is not None, 60
            )  # the daemon's first telemetry
            d = await (await c.get("/api/deploy")).json()
            assert d["machine"]["kind"] == "emu" and d["power"]["state"] in ("off", "fault")
            assert d["energized"] is False  # served with the power, from the same predicate
            assert len(d["power"]["drives"]) == 6
            assert (
                0 <= d["loop"]["target_gap_ms"] < 250
            )  # what jobdesk admits other work by (host/rtclient/machine.py target_gap_ms)
            ticks, over, skipped = (
                d["loop"][k] for k in ("ticks", "overruns", "skipped")
            )  # what jobdesk's bench log takes the share from
            assert ticks >= 0 and 0 <= over <= ticks and skipped is None  # (#1725: the daemon sends no skipped count)
            ticks0 = ticks
            await asyncio.sleep(0.5)
            d = await (await c.get("/api/deploy")).json()
            assert d["loop"]["ticks"] >= ticks0  # cumulative: two answers give the share between them

    run(go())


def test_a_sibling_reads_this_hubs_tree_from_api_deploy_as_the_watch_does(monkeypatch, tmp_path):
    """The watch's sum is only as good as the one number it reads from the sibling: footprint.peer_total on a real /api/deploy answer."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            origin = f"http://{c.server.host}:{c.server.port}"
            mine = (await (await c.get("/api/deploy")).json())["footprint"]["total_mb"]
            got = await asyncio.get_running_loop().run_in_executor(None, footprint.peer_total, origin)
            assert got is not None and got == pytest.approx(mine, abs=50) and got > 0

    asyncio.run(go())


def test_api_deploy_serves_the_hubs_process_tree_and_runs_its_watch(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            d = await (await c.get("/api/deploy")).json()
            fp = d["footprint"]
            assert (
                fp["processes"][0]["role"] == "hub" and fp["total_mb"] > 0
            )  # (a tree is served alone: the limits are the hubs' together, the watch's)
            assert d["schema"] == "sp2.deploy/1" and "uptime_s" in d  # (the hwc facts are all still there)

    asyncio.run(go())


def test_a_request_never_scans_the_process_table_itself(monkeypatch, tmp_path):
    """#807: the scan was nearly all of a request's time and grew with the machine's load. The watch's sample is served."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    scans = []
    children = psutil.Process.children
    monkeypatch.setattr(psutil.Process, "children", lambda self, *a, **k: scans.append(1) or children(self, *a, **k))

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            for _ in range(20):
                assert (await (await c.get("/api/deploy")).json())["footprint"]["total_mb"] > 0
            assert len(scans) <= 2  # (the watch's own; a request's own scan made it 20 or more)

    asyncio.run(go())


READ_S = 0.2  # s: how long the stubbed read takes (git describe and the assets' judge take 1 s on felix)


def _counting_facts(monkeypatch, tmp_path):
    """/api/deploy's fixed facts as a stub that counts its reads and takes a moment (`git describe` and the assets' judge take 1 s on felix)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    reads: list[float] = []

    def git():
        time.sleep(READ_S)
        reads.append(time.perf_counter())
        return "3ba6e4174bd5"

    monkeypatch.setattr(deployinfo, "git_text", git)
    monkeypatch.setattr(deployinfo, "extra_facts", lambda spec, rig=None: {"machine": {"kind": spec.kind}})
    return reads


def _deploy_app(warm: bool) -> web.Application:
    app = web.Application()
    app.router.add_get("/api/deploy", deployinfo.handler(machsel.MachineSpec(), lambda: None, None, app, warm=warm))
    return app


def test_the_first_request_after_a_restart_finds_the_facts_read(monkeypatch, tmp_path):
    """#807: the first /api/deploy of every hub took 1.0-1.4 s (git describe, the machine, the assets' judge: deploy_slow in real.err.log) and
    lanewatch's 1 s read took the hub for down. The server's own run reads them as soon as it is up."""
    reads = _counting_facts(monkeypatch, tmp_path)

    async def go():
        async with TestClient(TestServer(_deploy_app(warm=True))) as c:
            await asyncio.sleep(3 * READ_S)  # (a hub is up for a moment before a request comes)
            assert len(reads) == 1
            t0 = time.perf_counter()
            d = await (await c.get("/api/deploy")).json()
            assert time.perf_counter() - t0 < READ_S / 2 and d["sha"] == "3ba6e4174bd5"
            assert len(reads) == 1

    asyncio.run(go())


def test_requests_that_come_first_wait_for_the_one_read(monkeypatch, tmp_path):
    """Two first requests read the facts twice (two `deploy_slow` in one millisecond, 12-13): the read is made once, the other waits for it."""
    reads = _counting_facts(monkeypatch, tmp_path)

    async def go():
        async with TestClient(TestServer(_deploy_app(warm=False))) as c:
            got = await asyncio.gather(*[c.get("/api/deploy") for _ in range(4)])
            assert [r.status for r in got] == [200] * 4
            assert len(reads) == 1

    asyncio.run(go())


def test_the_hold_is_read_at_every_request_not_frozen_at_the_first(monkeypatch, tmp_path):
    """#1088: hwc builds `extra_facts` once, so a `hold` in them stayed what the hub's first request saw: held in the bench, `null` in /api/deploy."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(deployinfo, "git_text", lambda: "3ba6e4174bd5")
    monkeypatch.setattr(deployinfo, "extra_facts", lambda spec, rig=None: {"machine": {"kind": spec.kind}})

    async def go():
        async with TestClient(TestServer(_deploy_app(warm=False))) as c:
            assert (await (await c.get("/api/deploy")).json())["hold"] is None  # (the first request: nobody holds)
            holding.take(holding.record_path(), "a3-smoke", "chenliangyu", "a window")
            held = (await (await c.get("/api/deploy")).json())["hold"]
            assert (
                held and held["who"] == "chenliangyu" and "id" not in held
            )  # (the id is not for everybody: Hold.public)
            holding.release(holding.record_path(), "a3-smoke")
            assert (await (await c.get("/api/deploy")).json())["hold"] is None

    asyncio.run(go())


def test_the_stall_window_is_served_only_while_it_runs(monkeypatch, tmp_path):
    """jobdesk#104: the bench's queue reads `hold_off` (host/cal/zerogate.py) from /api/deploy at every look, so it is read per request; a hub
    with no machine session (the simulated one, or before it is built) serves none."""
    assert deployinfo.hold_off(None) is None and deployinfo.hold_off(SimpleNamespace(session=None)) is None
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(deployinfo, "git_text", lambda: "3ba6e4174bd5")
    monkeypatch.setattr(deployinfo, "extra_facts", lambda spec, rig=None: {"machine": {"kind": spec.kind}})
    off: list[dict | None] = [{"s": 48.0, "why": "the host stalled 469 ms (real-link) 12 s ago"}]
    monkeypatch.setattr(deployinfo, "hold_off", lambda live: off[0])

    async def go():
        async with TestClient(TestServer(_deploy_app(warm=False))) as c:
            assert (await (await c.get("/api/deploy")).json())["hold_off"] == {
                "s": 48.0,
                "why": "the host stalled 469 ms (real-link) 12 s ago",
            }
            off[0] = None
            assert "hold_off" not in await (await c.get("/api/deploy")).json()

    asyncio.run(go())
