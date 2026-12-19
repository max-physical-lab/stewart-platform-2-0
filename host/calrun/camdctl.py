"""camd's control POSTs (record, stop, profile), the hub's one path to camd (#1212). Reads of camd stay direct (vision/camd_http.py GETs)."""

from __future__ import annotations

import json
import urllib.request

from host.camera import camproxy


def camd_post(path: str, timeout: float = 5.0) -> dict:
    """camd's POST (the routes of vision/camd_http.py): {ok, msg}; OSError when camd is not answering."""
    req = urllib.request.Request(camproxy.CAMD + path, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def camd_control(action: str, **kw) -> dict:
    """One camd control POST (record / stop / profile). Arguments in the query (camd reads only the query); camd's refusal
    as {ok: False, msg}; OSError when camd is not answering."""
    import urllib.error
    from urllib.parse import urlencode

    args = {k: (int(v) if isinstance(v, float) and v.is_integer() else v) for k, v in kw.items() if v is not None}
    path = f"/{action}" + (f"?{urlencode(args)}" if args else "")
    try:
        return camd_post(path)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("msg")
        except ValueError:
            msg = None
        return {"ok": False, "msg": f"HTTP {e.code}: {msg or e.reason}"}
