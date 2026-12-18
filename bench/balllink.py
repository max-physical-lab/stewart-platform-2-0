"""The link log of the hub that ran a tape (host/base/eventlog.py): its stalls and faults during the run. bench/ballrun.py puts them in its report."""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

import numpy as np

from core import paths


@functools.lru_cache(maxsize=None)
def link_log(path: Path) -> list[dict[str, Any]]:
    out = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:  # (the last line of a log being written)
            continue
    return out


def link_events(mode_t: float) -> tuple[str, list[dict[str, Any]]] | None:
    """The link log (host/base/eventlog.py) of the hub that ran a tape: the one holding the tape's `mode` line's time. None: not here."""
    for path in sorted((paths.state_dir() / "links").glob("link-*.jsonl"), reverse=True):
        events = link_log(path)
        if any(e.get("kind") == "mode" and abs(e.get("t", -1e9) - mode_t) < 0.05 for e in events):
            return path.name, events
    return None


def stalls(events: list[dict[str, Any]], t0: float, secs: float) -> list[dict[str, Any]]:
    """The host's stalls and faults of the run that began at t0 (and the 3 s after it: a fault can follow its end), s since t0."""
    out = []
    for e in events:
        fault = e.get("kind") == "state" and e.get("state") == "fault"
        if (str(e.get("kind", "")).endswith("_stall") or fault) and 0 <= e.get("t", -1e9) - t0 <= secs + 3:
            out.append({"t_s": round(e["t"] - t0, 2), "kind": "fault" if fault else e["kind"], "ms": e.get("ms")})
    return out


def add_stalls(doc: dict[str, Any], events: list[dict[str, Any]], t: np.ndarray) -> None:
    """The stalls and faults of the hub that ran the tape, when its link log is here."""
    mode_t = next((e["t"] for e in events if e.get("type") == "log" and e.get("what") == "mode"), None)
    found = None if mode_t is None else link_events(mode_t)
    if found is not None:
        doc["link_log"], doc["stalls"] = found[0], stalls(found[1], float(t[0]), float(t[-1] - t[0]))
