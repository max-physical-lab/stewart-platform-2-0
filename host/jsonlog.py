"""host/jsonlog.py: the host's one log format. Every line the host writes through `logging` is one JSON object, stderr (launchd's
.err.log) or any handler it is given:

    {"ts": "2026-12-03T10:00:00.123+00:00", "level": "WARNING", "event": "ball_lag_not_fitted", "logger": "host.served.realtwin",
     "msg": "ball lag not fitted (...): Balance is unavailable until it is", "fields": {"ball": "..."}}

`event` is a snake_case name for what happened (the call site's, `event(...)`); a plain `logging` call with no event gets its logger's
name. `fields` is the call's structured detail (absent when there is none). `configure()` is called once, at the start of each host
process (host/server.py, host/emu/emulator.py); the CLI tools keep their stdout (their output is the product, not a log).
`event()` is the one call site helper: `event(log, logging.WARNING, "name", "text", why=..., n=3)`.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any, TextIO

HANDLER = "host-jsonlog"  # the handler's name: configure() replaces the one it installed and no other
_EVENT, _FIELDS = "jl_event", "jl_fields"  # the LogRecord attributes event() sets (extra=): kept off the record's own names


class JsonFormatter(logging.Formatter):
    """One record, one JSON line. Never raises for a field's value (default=str), and the message is the text already formatted."""

    def format(self, record: logging.LogRecord) -> str:
        obj: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": record.__dict__.get(_EVENT) or record.name,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        fields = record.__dict__.get(_FIELDS)
        if fields:
            obj["fields"] = fields
        if record.exc_info:
            obj["exc"] = self.formatException(record.exc_info)
        return json.dumps(obj, ensure_ascii=False, default=str)


def event(log: logging.Logger, level: int, name: str, msg: str, **fields: Any) -> None:
    """One log line for `log` at `level`, with its event name and fields."""
    log.log(level, msg, extra={_EVENT: name, _FIELDS: fields})


def configure(stream: TextIO | None = None, level: int = logging.INFO) -> None:
    """The root logger writes JSON lines to `stream` (default: stderr) at `level` and above. Idempotent: a second call replaces
    the handler this module installed, so a test or a re-entry leaves exactly one."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if h.name == HANDLER:
            root.removeHandler(h)
    h = logging.StreamHandler(sys.stderr if stream is None else stream)
    h.set_name(HANDLER)
    h.setFormatter(JsonFormatter())
    root.addHandler(h)
    root.setLevel(level)
