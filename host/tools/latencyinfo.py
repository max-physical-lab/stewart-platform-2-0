"""GET /api/latency: each stream's arrival latency as the hub's host measures it now (host/clock/latency.py LatencyMeter.table): the G474's
STATUS, the ESP's imu lines and pongs. {} before a session (or for a hub whose machine sends no stamped samples)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiohttp import web


def table(live) -> dict:
    """The table of `live`'s session's host (a RealLive), or {} without one."""
    session = None if live is None else live.session
    host = None if session is None else getattr(session, "host", None)
    meter = None if host is None else getattr(host, "latency", None)
    return {} if meter is None else meter.table()


def handler(live: Callable[[], object]) -> Callable[[web.Request], Awaitable[web.Response]]:
    async def serve(_request: web.Request) -> web.Response:
        return web.json_response({"streams": table(live())})

    return serve
