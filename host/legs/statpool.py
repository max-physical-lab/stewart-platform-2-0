"""X62: the run statistics off the control tick. The daemon starts one worker process (host/legs/statworker.py) at its start; a run's
end hands it the run's buffer (a helper thread pickles and writes it: the tick does neither), and the answer comes back on a reader
thread that only blocks on the pipe. Before the fix the fit ran in a thread of the daemon: 0.1 s of numpy holding the GIL, which stalled
the 800 Hz tick for 6-12 ms and a write with it (the W-C losses)."""

from __future__ import annotations

import json
import os
import pickle
import struct
import subprocess
import sys
import threading
from collections import deque
from typing import Callable

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the checkout that holds `host` (the worker's path)


class StatPool:
    def __init__(self, log: Callable[..., None] = print):
        self.log = log
        self.pending: deque[Callable[[dict], None]] = deque()
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        try:
            self.proc = subprocess.Popen([sys.executable, "-m", "host.legs.statworker"], cwd=ROOT, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, bufsize=0)
        except OSError as e:
            self.log("run stat worker cannot start:", repr(e))
            return
        threading.Thread(target=self._reader, name="run-stat-reader", daemon=True).start()

    def submit(self, buf: list, done: Callable[[dict], None]) -> None:
        """`done(res)` runs on the reader thread when the worker answers (in order). Returns at once."""
        if self.proc is None:
            done({"slow": True, "error": "run stat worker not running"})
            return
        threading.Thread(target=self._send, args=(buf, done), name="run-stat-send", daemon=True).start()

    def _send(self, buf: list, done: Callable[[dict], None]) -> None:
        payload = pickle.dumps(buf, protocol=pickle.HIGHEST_PROTOCOL)
        with self.lock:
            if self.proc is None or self.proc.stdin is None:
                done({"slow": True, "error": "run stat worker not running"})
                return
            self.pending.append(done)
            try:
                self.proc.stdin.write(struct.pack("<Q", len(payload)) + payload)
                self.proc.stdin.flush()
            except OSError as e:
                self.pending.pop()
                done({"slow": True, "error": f"run stat worker: {e!r}"})

    def _reader(self) -> None:
        out = self.proc.stdout if self.proc is not None else None
        while out is not None:
            head = out.read(8)
            if len(head) < 8:
                break  # the worker has gone: the jobs still pending are told so below
            (n,) = struct.unpack("<Q", head)
            res = json.loads(out.read(n))
            with self.lock:
                done = self.pending.popleft() if self.pending else None
            if done is not None:
                done(res)
        with self.lock:
            while self.pending:
                self.pending.popleft()({"slow": True, "error": "run stat worker exited"})
            self.proc = None
