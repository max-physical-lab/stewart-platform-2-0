"""The server's guard (host/server.py, hwc.serve.access): every request, the pages' files and the runs too, is this computer's."""

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from host.server import make_app

SELECTED_BY = ("web/*.html", "web/vendor/*.js")


def test_every_request_is_guarded_the_pages_files_and_runs_too():
    """hwc.serve.access guards the whole app (the static files and /runs/ skipped the check once):
    no session is built for it."""

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            for path in ("/control.html", "/runs/index.json", "/api/inspect", "/ws"):
                r = await c.get(path, headers={"Host": f"rebound.example:{c.port}"})
                assert r.status == 403 and "not this computer" in await r.text()
                r = await c.get(path, headers={"Origin": "http://evil.example"})
                assert r.status == 403 and "origin" in await r.text()
            assert (await c.get("/control.html")).status == 200

    asyncio.run(go())


def test_pages_files_are_gzipped_and_decode_to_the_file_itself():
    """The page's JS/CSS/vendor go out gzipped (#489: three 2.3 MB → 0.47 MB): fewer bytes on the wire, the decoded body is the file's own,
    a client that takes no gzip gets the file as is, and a folder or an escape is a 404, as with the static route it replaced."""
    from host.server import WEB

    big = next(p for p in sorted((WEB / "vendor").rglob("*.js")) if p.stat().st_size >= 100_000)
    url = "/" + big.relative_to(WEB).as_posix()

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.get(url, headers={"Accept-Encoding": "gzip"}, auto_decompress=False)
            assert r.status == 200 and r.headers["Content-Encoding"] == "gzip"
            assert int(r.headers["Content-Length"]) < big.stat().st_size // 2
            r = await c.get(url, headers={"Accept-Encoding": "gzip"})
            assert await r.read() == big.read_bytes()
            r = await c.get(url, headers={"Accept-Encoding": "identity"})
            assert "Content-Encoding" not in r.headers and await r.read() == big.read_bytes()
            assert (await c.get("/vendor")).status == 404
            assert (await c.get("/%2e%2e/pyproject.toml")).status == 404

    asyncio.run(go())


def test_every_page_is_stamped_with_the_build_the_host_answers_and_is_never_taken_from_a_cache():
    """A page loads itself again when its stamp and /api/deploy's `build` differ (web/shared/fresh.js): in one server they are the same constant,
    or a page would load itself without end. The page's answer has no validator, so a browser's copy of an older build's page is never reused."""
    from host.base.buildid import BUILD
    from host.server import WEB

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            assert BUILD and (await (await c.get("/api/deploy")).json())["build"] == BUILD
            for f in sorted(WEB.glob("*.html")):
                r = await c.get(f"/{f.name}", headers={"If-None-Match": '"x"'})
                text = await r.text()
                assert r.status == 200 and r.headers["Cache-Control"] == "no-cache"
                assert "ETag" not in r.headers and "Last-Modified" not in r.headers
                assert text.count(f'<meta name="build" content="{BUILD}">') == 1
            assert (await c.get("/nope.html")).status == 404

    asyncio.run(go())
