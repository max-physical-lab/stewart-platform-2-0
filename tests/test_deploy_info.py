"""GET /api/deploy (host/deployinfo.py, sp2.deploy/1): which service, commit, machine and state dir answer; guarded like every route."""

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from host import deployinfo, machsel
from host.server import make_app


@pytest.mark.parametrize(("text", "sha", "dirty"), [
    ("archive/rl-round1/main-docs-742-g3ba6e4174bd5", "3ba6e4174bd5", False),
    ("archive/rl-round1/main-docs-742-g3ba6e4174bd5-dirty", "3ba6e4174bd5", True),
    ("3ba6e4174bd5", "3ba6e4174bd5", False),
    ("3ba6e4174bd5-dirty", "3ba6e4174bd5", True),
    (None, None, False),
])
def test_sha_parsed_from_describe(text, sha, dirty):
    assert deployinfo.parse_describe(text) == (sha, dirty)


def test_api_deploy_sim_has_no_power(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_SERVICE", "sim")

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get("/api/deploy")
            assert r.status == 200
            d = await r.json()
            assert d["schema"] == "sp2.deploy/1" and d["service"] == "sim" and "power" not in d
            assert d["machine"] == {"kind": "sim", "device": None, "rig": "platform"} and d["calibration"] is None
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
    class session:  # noqa: N801 — stands in for a RealLive's session
        @staticmethod
        def status():
            return _Status()


def test_power_read_from_a_real_session_only():
    assert deployinfo.power_info(None) is None and deployinfo.power_info(object()) is None
    assert deployinfo.power_info(_Live()) == {"state": "off", "drives": ["off"] * 6}


def test_real_calibration_fact(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("SP2_CALIBRATION", raising=False)
    assert deployinfo.calibration(machsel.parse("emu")) is None
    assert deployinfo.calibration(machsel.parse("real:/dev/x")) == {"path": str(tmp_path / "calibration.json"), "sha256": None, "signed_off": False}
    (tmp_path / "calibration.json").write_text('{"meta": {"signed_off": true, "rev": 7}}')
    c = deployinfo.calibration(machsel.parse("real:/dev/x"))
    assert c is not None and c["signed_off"] and c["rev"] == 7 and len(c["sha256"]) == 64


@pytest.mark.slow
def test_api_deploy_emu_reports_power_off():
    """The emulated machine boots cold: /api/deploy says its drives are off (deploy/deploy-felix.sh's real gate reads this)."""
    from tests.realws import emu_server, run, until  # noqa: PLC0415 — the emulator's harness

    async def go():
        async with emu_server() as (c, hub, _live):
            await until(lambda: hub.live is not None, 60)
            d = await (await c.get("/api/deploy")).json()
            assert d["machine"]["kind"] == "emu" and d["power"]["state"] in ("off", "fault")
            assert len(d["power"]["drives"]) == 6
    run(go())
