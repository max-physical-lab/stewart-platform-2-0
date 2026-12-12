"""The hub's client of camd's detections (vision/camd.py detections, GET /detections): the one place the hub talks to that endpoint.

`head()` is the newest detection's number (a consumer starts from now); `detections(since, wait)` the ones after `since` (oldest first),
waiting up to `wait` s for one; `watch=False` takes camd's idle rate (1 a second) instead of
asking for its full rate. Each detection: {seq, mono (its frame's arrival, host monotonic), wall, ids, px}. `gap` counts those a
consumer missed when it fell behind camd's ring. camd unreachable or the camera dead: RuntimeError (the caller's row says why).
"""

from __future__ import annotations

import json

from host.camera import camproxy


def detections(since: int | None, wait: float = 0.0, watch: bool = True) -> dict:
    q = "" if since is None else f"?since={since}&wait={wait:g}" + ("" if watch else "&watch=0")
    code, body, _ = camproxy.fetch("/detections" + q, timeout=wait + 2.0)
    if code != 200:
        raise RuntimeError(f"camd /detections: {code} {body[:120]!r}")
    return json.loads(body)


def head() -> int:
    return int(detections(None)["head"])
