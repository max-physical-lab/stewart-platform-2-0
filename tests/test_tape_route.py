"""#416: a run's tape is reachable by its record name (`runs tape NAME --out F`: GET /tapes/<name>.tape.jsonl.gz), bytes as written; a
name that is not a record name, or a tape that is not there, is refused; nothing else in the tapes folder is served (no folder mount)."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from core import paths
from host.server import make_app
from host.session import machsel


def test_a_tape_is_served_by_its_name_and_nothing_else_of_the_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    tapes = paths.tapes_dir()
    tapes.mkdir(parents=True, exist_ok=True)
    body = b"\x1f\x8b gz bytes"
    (tapes / "run-1.tape.jsonl.gz").write_bytes(body)
    (tapes / "run-1.manifest.json").write_text("{}")
    (tapes / "sweep6.v2-1207.tape.jsonl.gz").write_bytes(body)  # (a record name with dots: `{name}` matches up to the suffix)
    app = make_app(machine=machsel.parse("real:/dev/null"))

    async def go():
        async with TestClient(TestServer(app)) as c:
            r = await c.get("/tapes/run-1.tape.jsonl.gz")
            assert r.status == 200 and await r.read() == body and r.headers["Content-Type"] == "application/gzip"
            assert (await c.get("/tapes/sweep6.v2-1207.tape.jsonl.gz")).status == 200
            assert (await c.get("/tapes/run-2.tape.jsonl.gz")).status == 404
            assert (await c.get("/tapes/run-1.manifest.json")).status != 200
            assert (await c.get("/tapes/..%2Frun-1.tape.jsonl.gz")).status != 200

    asyncio.run(go())
