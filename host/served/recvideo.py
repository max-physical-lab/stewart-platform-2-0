"""camd's video of a run (vision/camd_video.py), held by its recording: started at attach and stopped at detach, on a thread of its own, never
under the tick's lock. <board_dir>/<camd name>/{video.avi, rows.jsonl}; a row's `mono` is its frame's `t_exp` in the tape plus one
constant (bench/ballrun.py finds it from the data)."""

from __future__ import annotations

import logging
import re
import threading
from typing import ClassVar

from host import jsonlog

_LOG = logging.getLogger(__name__)


def camd_name(record: str) -> str:
    """A record name as camd takes one (1 to 40 of a-z 0-9 _ -)."""
    return re.sub(r"[^a-z0-9_-]", "-", record.lower())[:40]


class Video:
    """One run's video. camd films one run at a time, and a run is taken off and the next put on under one lock, so each asks for its own only
    when the last one's stop is answered: a record heard first would be refused, and a stop heard late would end the next run's video."""

    _last: ClassVar[threading.Thread | None] = None

    def __init__(self, record: str, seconds: float):
        self.name, self._over = camd_name(record), threading.Event()
        self.thread = threading.Thread(target=self._run, args=(seconds, Video._last), daemon=True, name="recvideo")
        self.thread.start()
        Video._last = self.thread

    def stop(self) -> None:
        self._over.set()

    def _post(self, action: str, **kw) -> bool:
        from host.calrun.camdctl import camd_control  # lazy: the camd client, only when a run is filmed

        try:
            ans = camd_control(action, **kw)
        except (
            OSError,
            ValueError,
        ) as e:  # camd down: said, the run goes on without its video
            jsonlog.event(
                _LOG, logging.WARNING, "video_refused", f"video {self.name}: {action}: {type(e).__name__}: {e}"
            )
            return False
        if not ans.get("ok"):  # camd refused (its words in msg): said, the run goes on without its video
            jsonlog.event(_LOG, logging.WARNING, "video_refused", f"video {self.name}: {action}: {ans.get('msg')}")
            return False
        return True

    def _run(self, seconds: float, last: threading.Thread | None) -> None:
        if last is not None:
            last.join()  # (it ends within its own `seconds`, and at once when its run is over)
        if not self._post("record", name=self.name, mode="video", seconds=seconds):
            return  # (not ours: no stop, which would end another's)
        if self._over.wait(seconds):  # (not waited out: camd ends it by itself at `seconds`)
            self._post("stop", mode="video")
