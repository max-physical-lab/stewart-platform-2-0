"""One emulated hub for one trial: started on its own port with its own state directory, driven for setup through the same CLI the agent gets, stopped after."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Protocol

ROOT = Path(
    os.environ.get("AGENTBENCH_TREE") or Path(__file__).resolve().parents[2]
)  # the tree the hub and the agent's CLI run from: one with its built products (its generated assets), fixed for a whole round
START_S = 120.0  # s a hub may take to answer its first `status` (30 s on a quiet machine, the host boots its world)


class Reads(Protocol):
    """What a grader reads of a hub: the digest and the CLI's last JSON line (a real `Hub`, or a stand-in in the tests)."""

    def state(self) -> dict: ...

    def cli(self, *args: str) -> dict: ...


class Hub:
    def __init__(self, port: int, scale: float = 0.5, extra: tuple[str, ...] = ()):
        self.port, self.scale, self.extra = (
            port,
            scale,
            extra,
        )  # (extra: the case's own server flags, e.g. the emulator's hidden ball)
        self.state_dir = Path(tempfile.mkdtemp(prefix="sp2bench."))
        self.proc: subprocess.Popen | None = None
        self.later: list[subprocess.Popen] = []  # (commands setup left running: stopped with the hub)
        self.used = {
            "calls": 0,
            "failed": 0,
            "bytes": 0,
        }  # what the CLI calls through this object cost: the oracle's are the task's ideal
        self.agent = False  # (True while the oracle plays the agent: it reads the short reply an agent reads; setup and grading read `--full`, #997)

    @property
    def url(self) -> str:
        return f"emu:{self.port}"

    def start(self) -> Hub:
        env = {**os.environ, "SP2_STATE_DIR": str(self.state_dir)}
        argv = [
            "uv",
            "run",
            "python",
            "-m",
            "host.server",
            "--booted",
            "--stage-max",
            "S2",
            "--camera",
            "emu",
            "--scale",
            f"{self.scale:g}",
            "--log",
            str(
                self.state_dir / "link.jsonl"
            ),  # (the host's stall and fault events: what an unmeasurable trial's evidence needs)
            *self.extra,
            str(self.port),
            "127.0.0.1",
        ]
        self.proc = subprocess.Popen(
            argv,
            cwd=ROOT,
            env=env,
            stdout=(self.state_dir / "hub.log").open("w"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            self._wait_up()
        except BaseException:
            self.stop()
            raise
        return self

    def _wait_up(self) -> None:
        assert self.proc is not None
        end = time.monotonic() + START_S
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"the hub exited ({self.proc.returncode}): {(self.state_dir / 'hub.log').read_text()[-400:]}"
                )
            if self.cli("status", timeout=20).get("ok"):
                return
            time.sleep(2)
        raise TimeoutError(
            f"no answer from the hub within {START_S:g} s: {(self.state_dir / 'hub.log').read_text()[-600:]}"
        )

    def argv(self, *args: str, who: str | None = None) -> list[str]:
        """The client command for `args`; `who` names the client (the agent's own is its session id): a script left playing by another client."""
        return [
            "uv",
            "run",
            "python",
            "-m",
            "host.client",
            "--hub",
            self.url,
            *(["--who", who] if who else []),
            *args,
            *([] if self.agent else ["--full"]),
        ]

    def cli(self, *args: str, timeout: float = 300.0) -> dict:
        """The CLI's own closing JSON document ({ok: false, error} when it printed none)."""
        try:
            text = subprocess.run(
                self.argv(*args), cwd=ROOT, capture_output=True, text=True, timeout=timeout
            ).stdout.strip()
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": {"code": "bench_timeout"}}
        out = text.splitlines()
        self.used["calls"] += 1
        self.used["bytes"] += len(text)
        try:
            got = json.loads(out[-1])
        except (IndexError, ValueError):
            got = {"ok": False, "error": {"code": "no_json", "message": "\n".join(out[-3:])}}
        self.used["failed"] += 0 if got.get("ok") else 1
        return got

    def background(self, *args: str, who: str | None = None) -> None:
        """A command left running (a script playing): the machine is busy when the agent arrives; `who` makes it another client's."""
        self.later.append(
            subprocess.Popen(
                self.argv(*args, who=who),
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        )

    def state(self) -> dict:
        return self.cli("status", timeout=30).get("state", {})

    def stop(self) -> None:
        for p in [*self.later, self.proc]:
            if p is not None and p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        shutil.rmtree(self.state_dir, ignore_errors=True)

    def __enter__(self) -> Hub:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
