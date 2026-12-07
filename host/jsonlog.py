"""host/jsonlog.py: the host's one log format, hw-console's `hwc.ops.jsonlog` (imported here so `from host import jsonlog` keeps working). Every
line the host writes through `logging` is one JSON object, stderr (launchd's .err.log) or any handler it is given:

    {"ts": "2026-12-03T10:00:00.123+00:00", "level": "WARNING", "event": "ball_lag_not_fitted", "logger": "host.served.realtwin",
     "msg": "ball lag not fitted (...): Balance is unavailable until it is", "fields": {"ball": "..."}}

`event` is a snake_case name for what happened (the call site's, `event(...)`); a plain `logging` call with no event gets its logger's
name. `fields` is the call's structured detail (absent when there is none). `configure()` is called once, at the start of each host
process (host/server.py, host/emu/emulator.py); the CLI tools keep their stdout (their output is the product, not a log).
`event()` is the one call site helper: `event(log, logging.WARNING, "name", "text", why=..., n=3)`.
"""

from hwc.ops.jsonlog import HANDLER, JsonFormatter, configure, event

__all__ = ["HANDLER", "JsonFormatter", "configure", "event"]
