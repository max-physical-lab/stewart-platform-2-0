"""One digest of the machine for an agent: what `status`, `watch` and the end of every command say about the state it left, built from one frame.

A frame says everything (host/session/hostframe.py), in the wire's shape for the pages; an agent needs the few facts that answer "what is it doing,
may I drive, what do I do next". The keys below are always there; the others only while they hold (a move under way, a script, a fault's
reason), so a quiet machine is a short line. Pure: a frame in, a dict out; the CLI prints it, the tests read it."""

from __future__ import annotations

from typing import Any

import numpy as np

POSE_DIGITS = 3  # mm and deg: the machine's own resolution is far coarser
SHOWN = ("move", "script", "stream", "limit", "recording")  # the host block's keys an agent sees while they are not null


def digest(frame: dict) -> dict:
    """The agent's view of `frame`: t, power (state, drives only when they are not all alike, fault, next), mode, pose, driver; and what is under way."""
    h, p = frame["host"], frame["host"]["power"]
    drives = list(p["drives"])
    out: dict[str, Any] = {
        "t": round(float(frame["t"]), 3),
        "power": p["state"],
        "mode": h["mode"],
        "pose": [round(float(x), POSE_DIGITS) for x in h["pose"]],
        "driver": frame.get("driver"),
    }
    if len(set(drives)) > 1:  # (six alike say nothing the state does not)
        out["drives"] = drives
    out["fault"] = p["fault"]
    out["next"] = list(p.get("next", []))  # the power verbs that take now, in the order back to `on` (host/safety/powerrules.py next_steps)
    if p.get("held"):
        out["held"] = p["held"]
    if h.get("lost"):
        out["lost"] = h["lost"]
    if h.get("unreachable"):
        out["unreachable"] = True
    if h.get("cancelled"):
        out["cancelled"] = h["cancelled"]
    for key in SHOWN:
        if h.get(key):
            out[key] = h[key]
    if (z := h.get("zeros") or {}).get("unverified"):
        out["zeros"] = z["reason"]
    if holder := (frame.get("lease") or {}).get("who"):
        out["lease_who"] = holder
    return out


def tracking(rows: list[tuple[float, list, list]]) -> dict | None:
    """What a run did, from the frames that came while it ran ((t, pose, setpoint) each, mm and deg): its length and how far the plate was from the
    setpoint it was told (translation mm, rotation deg; the worst and the rms). None with fewer than two frames."""
    if len(rows) < 2:
        return None
    t = [r[0] for r in rows]
    d = np.array([np.asarray(r[1], float) - np.asarray(r[2], float) for r in rows])
    mm, deg = np.linalg.norm(d[:, :3], axis=1), np.abs(d[:, 3:]).max(axis=1)
    return {
        "secs": round(t[-1] - t[0], 3),
        "frames": len(rows),
        "track_mm": {"max": round(float(mm.max()), 3), "rms": round(float(np.sqrt((mm**2).mean())), 3)},
        "track_deg": {"max": round(float(deg.max()), 3), "rms": round(float(np.sqrt((deg**2).mean())), 3)},
    }
