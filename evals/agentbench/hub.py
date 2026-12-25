"""The hub an operator works on: one that is already up (`HubAt`), or one started here with its own emulated machine, port and state directory (`Hub`).
Both are driven through the client's own command line, as a person drives them.

As a program it is `host.server` that also takes the emulator's fault lines (host/emu/emulator.py `command`) on its stdin."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.paths import ROOT

START_S = 120.0  # s a hub may take to its first answer (it builds its world: 30 s on a quiet machine)
WAIT_S = 90.0  # s of wall clock for a state to come about (an emulated machine runs at half speed, slower under load)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class HubAt:
    """The hub at `url`, as `host.client --hub` takes it."""

    def __init__(self, url: str):
        self.url = url
        self.others: list[subprocess.Popen] = []

    def _argv(self, args: tuple[str, ...], who: str) -> list[str]:
        return [*"uv run python -m host.client --hub".split(), self.url, "--who", who, *args, "--full"]

    def cli(self, *args: str, timeout: float = 300.0) -> dict[str, Any]:
        """The client's closing JSON document ({ok: false, error} when there was none)."""
        try:
            done = subprocess.run(
                self._argv(args, "bench"), cwd=ROOT, capture_output=True, text=True, timeout=timeout
            ).stdout
            return json.loads(done.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"no answer within {timeout:g} s"}
        except (IndexError, ValueError):
            return {"ok": False, "error": "the client printed no document"}

    def do(self, *args: str, timeout: float = 300.0) -> dict[str, Any]:
        """A command that must take effect."""
        got = self.cli(*args, timeout=timeout)
        if not got.get("ok"):
            raise RuntimeError(f"{' '.join(args)}: {got.get('error')}")
        return got

    def state(self) -> dict[str, Any]:
        return self.do("status", timeout=30)["state"]

    def until(self, what: str, there: Callable[[], object], secs: float = WAIT_S) -> None:
        end = time.monotonic() + secs
        while not there():
            if time.monotonic() > end:
                raise RuntimeError(f"not within {secs:g} s: {what}; state {self.state()}")
            time.sleep(1.0)

    def somebody(self, *args: str) -> None:
        """Another client's command, left running."""
        quiet = subprocess.DEVNULL
        argv = self._argv(args, "operator-b")
        self.others.append(subprocess.Popen(argv, cwd=ROOT, stdout=quiet, stderr=quiet, start_new_session=True))

    def close(self) -> None:
        for p in self.others:
            _end(p)


class Hub(HubAt):
    """An emulated machine's hub, up while the `with` lasts. `extra`: more of the server's flags. `keep`: where its state directory goes at the end."""

    def __init__(self, port: int, scale: float = 0.5, extra: tuple[str, ...] = (), keep: Path | None = None):
        super().__init__(f"emu:{port}")
        self.state_dir = Path(tempfile.mkdtemp(prefix="sp2bench."))
        self.keep = keep
        flags = f"--booted --stage-max S2 --camera emu --scale {scale:g} --log {self.state_dir}/link.jsonl".split()
        self.argv = [*"uv run python -m evals.agentbench.hub".split(), *flags, *extra, str(port), "127.0.0.1"]
        self.proc: subprocess.Popen[str] | None = None

    def _said(self) -> str:
        return (self.state_dir / "hub.log").read_text()[-600:]

    def __enter__(self) -> Hub:
        env = {**os.environ, "SP2_STATE_DIR": str(self.state_dir)}
        with (self.state_dir / "hub.log").open("w") as log:
            self.proc = proc = subprocess.Popen(
                self.argv,
                cwd=ROOT,
                env=env,
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=log,
                text=True,
                start_new_session=True,
            )

        def up() -> bool:
            if proc.poll() is not None:
                raise RuntimeError(f"the hub ended ({proc.returncode}): {self._said()}")
            return bool(self.cli("status", timeout=20).get("ok"))

        try:
            self.until("the hub's first answer", up, START_S)
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def emulator(self, line: str) -> None:
        """A fault of the emulated machine: a line of host/emu/emulator.py `command`."""
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def close(self) -> None:
        super().close()
        if self.proc:
            _end(self.proc)
        if self.keep:
            shutil.move(self.state_dir, self.keep)
        else:
            shutil.rmtree(self.state_dir, ignore_errors=True)


def _end(p: subprocess.Popen) -> None:
    if p.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(20)


def main() -> None:
    from host.emu.process import EmuProcess
    from host.server import main as serve

    made: list[EmuProcess] = []  # (a `sim reset` makes another)
    ready = EmuProcess.__post_init__

    def noted(self: EmuProcess) -> None:
        ready(self)
        made.append(self)

    def lines() -> None:
        for line in sys.stdin:
            made[-1].command(line.strip())

    EmuProcess.__post_init__ = noted
    threading.Thread(target=lines, name="emulator-lines", daemon=True).start()
    serve()


if __name__ == "__main__":
    main()
