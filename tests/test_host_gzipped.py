"""Large build products served gzipped (hwc.serve.gzipped): compressed once per version of the file,
revalidated to 304 by ETag, a rebuilt file never served stale; small files and clients that do
not take gzip get the file as is; nothing outside the root."""

import asyncio
import gzip
import os

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from hwc.serve import gzipped


def test_large_assets_gzipped_cached_revalidated_and_never_stale(tmp_path):
    big, small = tmp_path / "model.glb", tmp_path / "rig.json"
    big.write_bytes(b"mesh " * 40_000)
    small.write_text("{}")
    (tmp_path.parent / "secret").write_text("no")
    app = web.Application()
    app.router.add_get("/assets/{name:.+}", gzipped.handler(tmp_path))

    async def go():
        async with TestClient(TestServer(app)) as c:
            gz = {"Accept-Encoding": "gzip"}
            r = await c.get("/assets/model.glb", headers=gz, auto_decompress=False)
            assert r.headers["Content-Encoding"] == "gzip" and r.headers["Content-Type"] == "model/gltf-binary"
            assert gzip.decompress(await r.read()) == big.read_bytes()
            assert r.headers["X-Decoded-Length"] == str(big.stat().st_size)  # the bytes a page reads
            etag = r.headers["ETag"]
            r = await c.get("/assets/model.glb", headers=gz | {"If-None-Match": etag})
            assert r.status == 304
            big.write_bytes(b"new mesh " * 40_000)  # rebuilt: a new version, recompressed
            os.utime(big, ns=(1, 10**18))
            r = await c.get("/assets/model.glb", headers=gz | {"If-None-Match": etag})
            assert r.status == 200 and r.headers["ETag"] != etag and await r.read() == big.read_bytes()
            r = await c.get("/assets/model.glb", headers={"Accept-Encoding": "identity"}, auto_decompress=False)
            assert "Content-Encoding" not in r.headers and await r.read() == big.read_bytes()
            r = await c.get("/assets/rig.json", headers=gz, auto_decompress=False)
            assert "Content-Encoding" not in r.headers
            assert (await c.get("/assets/..%2Fsecret")).status == 404

    asyncio.run(go())
