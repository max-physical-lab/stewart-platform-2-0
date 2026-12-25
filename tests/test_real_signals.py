"""SIGHUP and SIGTERM end `host.server --machine emu` through the session's close(stop=True): the link is closed (the event log's
`closed`), the emulator child goes with it, and the process exits. The server is a real subprocess on a free port; nothing but the
emulator's pty is opened."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from aiohttp import ClientConnectorError, ClientSession, WSMsgType

from core import stateformat
from tests.emufix import SCALE

ROOT = Path(__file__).resolve().parents[1]


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _built(port: int, proc) -> None:
    """The first page's hello: the session is built and served. Only "not listening yet" is waited out; any other answer (a
    session that failed to build closes the page) fails at once with what the server said, not after 600 rebuilds."""
    async with ClientSession() as c:
        for _ in range(600):
            assert proc.poll() is None, "the server exited before it was up"
            try:
                ws = await c.ws_connect(f"http://127.0.0.1:{port}/ws")
            except ClientConnectorError:
                await asyncio.sleep(0.5)
                continue
            async with ws:
                msg = await asyncio.wait_for(ws.receive(), 180)
                assert msg.type == WSMsgType.TEXT, (
                    f"the server answered the first page with {msg.type.name} {msg.data} {msg.extra}"
                )
                got = json.loads(msg.data)
                assert got["type"] == "hello", f"the first message was not a hello: {got}"
                return
    raise AssertionError("the server never listened")


@pytest.mark.parametrize(
    ("sig", "held", "left"),
    [(signal.SIGHUP, None, stateformat.FORMAT), (signal.SIGTERM, stateformat.FORMAT + 1, stateformat.FORMAT + 1)],
)
def test_a_signal_closes_the_link_and_the_server_exits(sig, held, left, tmp_path):
    """The exit is the signal's status (128 + its number, docs/entrypoints.md) and the log names the signal (event signal_received). While it
    served, its state folder had its format's number (core/stateformat.py): its own on a new folder, a newer version's never lowered."""
    log, port, err = tmp_path / "link.jsonl", _port(), tmp_path / "server.err"
    number = tmp_path / "state" / stateformat.NAME
    if held is not None:
        number.parent.mkdir()
        number.write_text(f"{held}\n")
    with err.open("w") as errf:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "host.server",
                str(port),
                "--machine",
                "emu",
                "--scale",
                str(SCALE),
                "--log",
                str(log),
            ],
            cwd=ROOT,
            env={**os.environ, "SP2_STATE_DIR": str(number.parent)},
            stdout=subprocess.DEVNULL,
            stderr=errf,
        )
        try:
            asyncio.run(_built(port, proc))
            assert int(number.read_text()) == left
            proc.send_signal(sig)
            proc.wait(timeout=60)
        finally:
            if proc.poll() is None:
                proc.kill()
    kinds = [json.loads(line)["kind"] for line in log.read_text().splitlines()]
    assert "closed" in kinds, kinds[-5:]
    assert kinds.count("closed") == 1
    assert proc.returncode == 128 + int(sig), proc.returncode
    records = [json.loads(line) for line in err.read_text().splitlines() if '"signal_received"' in line]
    assert records and records[0]["fields"]["signal"] == sig.name and records[0]["fields"]["first"] is True, records


def test_a_second_stop_signal_during_shutdown_is_logged_not_raised():
    """The first stop signal raises GracefulExit (run_app's close); one that arrives during that close is only logged, since raised
    there it would escape run_app and exit 1 silently. The exit status is set by the first one (hwc.serve.lifecycle.serve_with_signals)."""
    from aiohttp.web_runner import GracefulExit

    from hwc.serve import lifecycle

    received: list[signal.Signals] = []
    with pytest.raises(GracefulExit):
        lifecycle.on_signal(signal.SIGTERM, received)
    lifecycle.on_signal(signal.SIGINT, received)  # no raise
    assert received == [signal.SIGTERM, signal.SIGINT]
