"""SIGHUP and SIGTERM end `host.server --machine emu` through the session's close(stop=True): the link is closed (the event log's
`closed`), the emulator child goes with it, and the process exits. The server is a real subprocess on a free port; nothing but the
emulator's pty is opened."""

import asyncio
import json
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from aiohttp import ClientSession

ROOT = Path(__file__).resolve().parents[1]


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _built(port: int, proc) -> None:
    """The first page's hello: the session is built and served."""
    async with ClientSession() as c:
        for _ in range(600):
            assert proc.poll() is None, "the server exited before it was up"
            try:
                async with c.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                    msg = await asyncio.wait_for(ws.receive(), 180)
                    if json.loads(msg.data)["type"] == "hello":
                        return
            except Exception:
                pass
            await asyncio.sleep(0.5)
    raise AssertionError("the server never served a hello")


@pytest.mark.parametrize("sig", [signal.SIGHUP, signal.SIGTERM])
def test_a_signal_closes_the_link_and_the_server_exits(sig, tmp_path):
    log, port = tmp_path / "link.jsonl", _port()
    proc = subprocess.Popen([sys.executable, "-m", "host.server", str(port), "--machine", "emu", "--scale", "0.25", "--log", str(log)],
                            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        asyncio.run(_built(port, proc))
        proc.send_signal(sig)
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    kinds = [json.loads(line)["kind"] for line in log.read_text().splitlines()]
    assert "closed" in kinds, kinds[-5:]
    assert kinds.count("closed") == 1
