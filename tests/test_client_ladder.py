"""#1133: `host.client ladder` answers with the hub's stages (the reply carries the request's id, and the client takes it as the command's result)."""

import asyncio
import json

from host.client import cli
from tests.realws import emu_server, run


def test_ladder_says_which_stages_passed(capsys):
    def ladder(url: str) -> None:
        try:
            cli.main(["--hub", url, "ladder"])
        except SystemExit as e:
            assert not e.code, e.code

    async def body() -> None:
        async with emu_server(scale=1.0) as (c, _hub, _live):
            await asyncio.to_thread(ladder, f"http://127.0.0.1:{c.port}")

    run(body(), timeout=200)
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert doc["ok"] and "stages" in doc["result"], doc
