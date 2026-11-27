"""Durable experiment journal and legacy-compatible capture; never write on the CAN reader."""
from __future__ import annotations

import gzip
import json
import queue
import threading
import time
import uuid
from pathlib import Path

from source import provenance

from .bridge import Capture

ROOT = Path(__file__).resolve().parent.parent / "design" / "out" / "bench-lab"


class Recording:
    def __init__(self, meta: dict, root: Path = ROOT, capacity: int = 8192):
        self.id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        self.path = root / self.id
        (self.path / "raw").mkdir(parents=True, exist_ok=False)
        self.meta = dict(meta)
        self.cap: Capture | None = None
        self.started_wall = time.time()
        self.error = ""
        self.dropped = 0
        self.git = provenance.commit()  # the source the run was taken with (manifest.json `git`)
        self._queue: queue.Queue[dict | None] = queue.Queue(maxsize=capacity)
        self._done = threading.Event()
        # Open synchronously: a run must not start if storage cannot be created.
        self._stream = gzip.open(self.path / "events.jsonl.gz", "wt", encoding="utf-8")
        try:
            self._manifest("running")
        except BaseException:
            self._stream.close()
            raise
        self._thread = threading.Thread(target=self._write, name="bench-log", daemon=True)
        self._thread.start()

    def _manifest(self, status: str):
        dest = self.path / "manifest.json"
        temp = self.path / "manifest.tmp"
        temp.write_text(json.dumps({"id": self.id, "status": status, "meta": self.meta, "git": self.git,
                                    "started_wall": self.started_wall, "error": self.error,
                                    "dropped_events": self.dropped}, ensure_ascii=False, indent=2))
        temp.replace(dest)

    def emit(self, event: dict) -> bool:
        if self.error or self._done.is_set():
            return False
        try:
            self._queue.put_nowait(event)
            return True
        except queue.Full:
            self.dropped += 1
            self.error = "recording queue full"
            return False

    def _write(self):
        try:
            with self._stream as stream:
                while True:
                    try:
                        event = self._queue.get(timeout=0.25)
                    except queue.Empty:
                        stream.flush()
                        continue
                    if event is None:
                        break
                    stream.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
                stream.flush()
        except Exception as exc:
            self.error = f"recording write failed: {exc}"
        finally:
            self._done.set()

    def finish(self, cap, status: str):
        deadline = time.monotonic() + 5
        while not self._done.is_set() and time.monotonic() < deadline:
            try:
                self._queue.put(None, timeout=0.1)
                break
            except queue.Full:
                continue
        self._thread.join(max(0, deadline - time.monotonic()))
        if not self._done.is_set():
            self.error = "recording writer did not finish"
        # Compatible with bench.metrics.load and existing campaign raw readers.
        doc = {"meta": self.meta, "cfg": self.meta.get("config", {}), "t_wall": [self.started_wall, time.time()],
               "frames": cap.frames, "sends": cap.sends, "timeouts": cap.timeouts, "errors": cap.errors}
        with gzip.open(self.path / "raw" / "experiment.json.gz", "wt", encoding="utf-8") as stream:
            json.dump(doc, stream)
        self._manifest("incomplete" if self.error or self.dropped else status)
