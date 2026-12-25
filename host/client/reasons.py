"""Why a motion did not arrive: a Move's from the hub's job record, a stream's from what the frames and its score show (host/client/api.py)."""

import re

from host.base.refused import Refused


def behind(h: dict, since: list) -> str | None:
    """The host block's own word on a tick that ran late *during the motion* (`tick`: host/served/rtrun.py jitter, counted since the hub started, so
    the count at the motion's start (`since`: the (t, overruns, skipped) row of the last frame before it, or none) is taken off); None: none did."""
    t = h.get("tick") or {}
    if not since or "overruns" not in t:
        return None
    over = t["overruns"] - since[0][1]
    skipped = (
        None if t.get("skipped") is None or since[0][2] is None else t["skipped"] - since[0][2]
    )  # (None: the daemon sends no skipped count; a frame from before it said None carries one)
    if over <= 0 and (skipped is None or skipped <= 0):
        return None
    said_skipped = "skipped ticks not measured by the daemon" if skipped is None else f"{skipped} skipped ticks"
    return (
        f"no fault, loss, cancel or limit, but the host's tick ran late during it: {over} overruns and {said_skipped}, "
        f"worst {t.get('max_ms', 0.0):.0f} ms late over its last ticks (the host behind real time drops late targets: `fw log`)"
    )


def move_why(record: dict, mm: float, deg: float) -> str | None:
    """The job record's (host/served/jobs.py) own reason, `done` or not; else, when it does not say `done`, the Stop or the distance left."""
    if said := record["evidence"][-1].get("why") or record.get("reason"):
        return said
    if record.get("outcome") == "done":
        return None
    if record.get("stopped"):
        return "a Stop"
    if record["status"] != "ended":
        return "the hub does not know how it ended"
    if record["outcome"] == "stale":
        return "the encoders' reads were too old: where the plate stopped is not known"
    return f"the plate stopped {mm:.2f} mm, {deg:.2f} deg from the target"


def saved_as(refusal: str) -> str | None:
    """The name a refused `routines save` says this compiled routine is already under (host/routines/store.py), else None."""
    m = re.search(r"already saved as '([^']+)'", refusal)
    return None if m is None else m.group(1)


def counts_line(score: dict) -> str | None:
    """Whether a run's tracking numbers count, in one line, from its score's loop verdict (host/safety/ladder.py loop_health); None: it has none."""
    if not (loop := score.get("loop")):
        return None
    if (
        skipped := loop.get("skipped")
    ) is None:  # (the daemon counts no skipped ticks: the line rests on the measured overruns)
        late = f"{loop['overruns']} of {loop['ticks']} host ticks late (skipped ticks not measured), load1 {loop.get('load1')}"
    else:
        late = f"{loop['overruns'] + skipped} of {loop['ticks']} host ticks late or never, load1 {loop.get('load1')}"
    if loop["valid"]:
        return f"yes by the host loop's counts ({late}); a loaded computer can still raise a reading"
    return f"no ({late}): {loop['why']}"


def stale_reads(score: dict) -> str | None:
    """What a score cannot be trusted for when any of its samples had a read older than the firmware's limit (#683, #635): the pose there is old reads,
    so the score leaves those samples out of its track errors and says nothing about the plate then. Most of them stale: the host was behind real time."""
    r = score.get("read") or {}
    share = r.get("stale_share") or 0
    if not share > 0:
        return None
    if silent := [str(i) for i, leg in enumerate(r.get("legs_ms") or []) if leg is None]:
        return f"no encoder read from leg {', '.join(silent)} in the whole window (a drive or its CAN bus is silent): the pose and the track errors cannot be judged"
    said = f"{share:.0%}" if share >= 0.01 else "under 1%"
    if (
        oldest := (r.get("age_ms") or {}).get("max")
    ) is None:  # (no sample had all six legs read: no age to say, and no ground to blame the host)
        return f"a leg had no encoder read yet for {said} of it: the pose and the track errors cannot be judged"
    behind_host = ": the host was behind real time" if share > 0.5 else ""
    return (
        f"the encoders' reads were older than {r['limit_ms']:g} ms for {said} of it (up to {oldest} ms){behind_host}; "
        "the track errors leave those samples out: where the plate was then was not measured"
    )


def late_reads(score: dict) -> str | None:
    """Why a motion ended short when the reads say it: most of its samples were stale."""
    return stale_reads(score) if ((score.get("read") or {}).get("stale_share") or 0) > 0.5 else None


def short_why(h: dict, score: dict, ticks: list, t_cmd: float, mm: float, deg: float) -> str:
    """Why a motion stopped short of its target, the first the host block or the score says (host/client/api.py follow_stream): a fault, a loss, a
    cancel, a limit, the machine's power state, late reads, a late tick during it; else the distance the plate stopped at."""
    return (
        h["power"]["fault"]
        or h["lost"]
        or h["cancelled"]
        or h.get("limit")
        or (None if h["power"]["state"] == "on" else f"the machine is {h['power']['state']}")
        or late_reads(score)
        or behind(h, [x for x in ticks if x[0] <= t_cmd][-1:] or ticks[:1])
        or f"no fault, loss, cancel or limit in the frames: the plate stopped {mm:.2f} mm, {deg:.2f} deg from the target"
    )


def written(said: dict) -> dict:
    """The hub's word on a recording: its `recorded` message, or Refused with why it was not written (host/served/realrecord.py, #890)."""
    if said.get("type") == "error":
        raise Refused(said["message"], re="record")
    return said
