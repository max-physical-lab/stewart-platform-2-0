"""The hub's view of camd: /api/camera/status, /api/camera/snap, /api/camera/stream. camd runs on this machine's loopback
(paths.url("camd")); each call is a blocking HTTP read, made in a thread so the hub's loop never waits on the camera.

The stream is a pass-through of camd's /stream at fps 10 and 640 wide (camd caps the rate at 5); at most two stream clients
here, a third gets 503. camd unreachable: 503 {"camera": "down"}.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from aiohttp import web

from core import paths

CAMD = paths.url("camd")
STATUS_TTL = 1.0  # s: health() asks camd at most this often (calreads.status and frame.cal read it per frame)
STREAM_CLIENTS = 2  # stream clients served at once; a third gets 503
STREAM_QUERY = "/stream?fps=10&w=640"
UP_TIMEOUT = 5.0  # s: camd silent this long (a stalled camera) ends the stream, so a gone client's slot is freed and the page's retry finds one
WRITE_TIMEOUT = 5.0  # s: a page that takes no bytes this long (asleep, off Wi-Fi: no reset, so TCP's retries would hold the write for minutes) ends its stream (#395)
_cache: dict = {"t": -1e9, "v": {"camera": "down"}}
_cache_lock = threading.Lock()
_streams = threading.BoundedSemaphore(STREAM_CLIENTS)


def streams_free() -> int:
    """The stream slots not held (STREAM_CLIENTS when no client streams)."""
    return _streams._value  # (the stdlib semaphore keeps its count private)


class _Conn(threading.local):
    held: tuple[str, http.client.HTTPConnection] | None = (
        None  # (CAMD, connection) of this thread, None until its first one (a threading.local's default is per thread)
    )


thread_conn = _Conn()  # one keep-alive connection a thread (#491: a TCP connection per poll was ~90 a s)


def drop_conn() -> None:
    held = thread_conn.held
    thread_conn.held = None
    if held is not None:
        held[1].close()


def _connection(timeout: float) -> tuple[http.client.HTTPConnection, bool]:
    """This thread's connection to camd (CAMD as it is now: a test or a rebuilt table moves it), and whether it was opened before."""
    held = thread_conn.held
    if held is not None and held[0] == CAMD:
        held[1].timeout = timeout
        if held[1].sock is not None:
            held[1].sock.settimeout(timeout)
        return held[1], True
    drop_conn()
    addr = urllib.parse.urlsplit(CAMD)
    assert addr.hostname is not None  # paths.url("camd") is an http URL with a host
    c = http.client.HTTPConnection(addr.hostname, addr.port, timeout=timeout)
    thread_conn.held = (CAMD, c)
    return c, False


def fetch(path: str, timeout: float = 3.0):
    """(status, body bytes, content type) from camd; raises OSError when camd is not answering (as urllib did: a camd error status
    is an answer, not an exception). A connection camd closed while idle is replaced once; a timeout is not retried."""
    for attempt in (0, 1):
        c, reused = _connection(timeout)
        try:
            c.request("GET", path)
            r = c.getresponse()
            body = r.read()
        except OSError as e:
            drop_conn()
            if reused and attempt == 0 and not isinstance(e, TimeoutError):
                continue
            raise
        except http.client.HTTPException as e:  # a malformed answer: not camd's protocol
            drop_conn()
            raise OSError(f"camd {path}: {e!r}") from e
        return r.status, body, r.getheader("Content-Type", "")
    raise AssertionError("unreachable: the second attempt returns or raises")


def health() -> dict:
    """camd's /status as a dict, cached for STATUS_TTL; {"camera": "down"} when camd does not answer (blocking: call it in a thread)."""
    with _cache_lock:
        if time.monotonic() - _cache["t"] < STATUS_TTL:
            return _cache["v"]
    try:
        _, body, _ = fetch("/status", timeout=1.0)
        v = json.loads(body)
    except (OSError, ValueError):
        v = {"camera": "down"}
    with _cache_lock:
        _cache["t"], _cache["v"] = time.monotonic(), v
    return v


def _down(msg: str = "camd is not answering") -> web.Response:
    return web.json_response({"camera": "down", "msg": msg}, status=503)


async def status(_request: web.Request) -> web.Response:
    try:
        code, body, ctype = await asyncio.to_thread(fetch, "/status")
    except OSError:
        return _down()
    return web.Response(body=body, status=code, content_type=ctype.split(";")[0] or "application/json")


async def snap(_request: web.Request) -> web.Response:
    try:
        code, body, ctype = await asyncio.to_thread(fetch, "/snap")
    except OSError:
        return _down()
    return web.Response(body=body, status=code, content_type=ctype.split(";")[0] or "image/jpeg")


async def stream(request: web.Request) -> web.StreamResponse:
    if not _streams.acquire(blocking=False):
        return web.json_response({"ok": False, "msg": f"{STREAM_CLIENTS} stream clients already"}, status=503)
    try:
        up = await asyncio.to_thread(urllib.request.urlopen, CAMD + STREAM_QUERY, None, UP_TIMEOUT)
    except urllib.error.HTTPError as e:  # camd refused the stream (its limit, or the camera is dead)
        _streams.release()
        return web.json_response({"ok": False, "msg": f"camd: {e.code}"}, status=e.code)
    except (OSError, http.client.HTTPException):  # camd unreachable, or the port answers in something that is not HTTP
        _streams.release()
        return _down()
    except BaseException:  # cancelled, or anything unforeseen: the slot is not kept
        _streams.release()
        raise
    resp = web.StreamResponse(headers={"Content-Type": up.headers.get("Content-Type", "multipart/x-mixed-replace")})
    try:
        await resp.prepare(request)
        while chunk := await asyncio.to_thread(up.read1, 65536):
            try:
                await asyncio.wait_for(resp.write(chunk), WRITE_TIMEOUT)
            except TimeoutError:  # the page stopped reading with no reset: its connection is dropped (a close would wait on the unsent bytes)
                if (
                    request.transport is not None
                ):  # (camd's silence is a TimeoutError too, from read1: it ends the stream below, the page kept)
                    request.transport.abort()
                break
    except (OSError, http.client.HTTPException):
        pass  # the page went away (a reset), or camd went silent for UP_TIMEOUT (a socket timeout): the stream ends, the slot is freed below
    finally:
        up.close()
        _streams.release()
    return resp


def handlers() -> dict[tuple[str, str], Callable]:
    """/api/camera/*'s (path, method) -> handler (host/server.py registers them)."""
    return {
        ("/api/camera/status", "GET"): status,
        ("/api/camera/snap", "GET"): snap,
        ("/api/camera/stream", "GET"): stream,
    }
