"""The run statistics' worker process (X62): `python -m host.legs.statworker`, started once by StatPool (host/legs/statpool.py).

Frames on stdin and stdout: an 8-byte little-endian length, then the payload. In: a pickled run buffer (the daemon's per-tick
(t, cmd, read) rows). Out: the runstat.stat result as JSON, or {"slow": true, "error": ...} when it cannot be computed. The fit
(about 0.1 s of numpy) runs here, in its own interpreter, so it never holds the GIL the control tick needs (X62)."""

from __future__ import annotations

import json
import pickle
import struct
import sys

from . import runstat


def main() -> int:
    rd, wr = sys.stdin.buffer, sys.stdout.buffer
    while True:
        head = rd.read(8)
        if len(head) < 8:
            return 0  # the daemon closed the pipe
        (n,) = struct.unpack("<Q", head)
        buf = pickle.loads(rd.read(n))
        try:
            res = runstat.stat([b[0] for b in buf], [b[1] for b in buf], [b[2] for b in buf])
        except Exception as e:  # noqa: BLE001 — the run's file says why its stat is missing; the worker lives on
            res = {"slow": True, "error": repr(e)}
        out = json.dumps(res, default=lambda o: o.tolist() if hasattr(o, "tolist") else float(o)).encode()
        wr.write(struct.pack("<Q", len(out)) + out)
        wr.flush()


if __name__ == "__main__":
    raise SystemExit(main())
