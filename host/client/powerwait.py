"""What ends a client's wait for a power action (host/client/api.py `power`), apart from the client so that it is tested without a hub."""

from __future__ import annotations

Left = tuple[
    str | None, int | None
]  # (the fault the machine was in, the hub's count of Enables the G474 had processed): what an Enable sent now leaves


def left_of(frame: dict | None) -> Left | None:
    """The fault (its text) the machine is in on `frame`, with the Enables the G474 had processed by then (host.link.enables_acked, #984; None: a hub
    that does not count them). None when the machine is not in a fault: an Enable from there leaves nothing the frames could be mistaken for."""
    if frame is None or frame["host"]["power"]["state"] != "fault":
        return None
    return frame["host"]["power"]["fault"], (frame["host"].get("link") or {}).get("enables_acked")


def answered(frame: dict, want: tuple[str | None, ...], left: Left | None) -> bool:
    """True when `frame` ends the wait: its power state is one of `want`, except while it still says the fault an Enable left (#984): sent from a
    fault (#953), the frames say that fault until the machine answers. The answer is the hub's count of processed Enables rising (the G474 has
    taken it: the status beside the count is what came of it, and a fault of the same text then is a new fault, said as a refusal); a hub that
    does not count (no `enables_acked`) is answered by another fault or by `on`. Another fault is one with another text: the daemon tells the text
    apart from the state (`board_fault`), so a frame, or the one the Enable left, can say a fault without its text."""
    p = frame["host"]["power"]
    if p["state"] not in want:
        return False
    if p["state"] != "fault" or left is None:
        return True
    if p["fault"] != left[0] and None not in (p["fault"], left[0]):
        return True
    n = (frame["host"].get("link") or {}).get("enables_acked")
    return n is not None and left[1] is not None and n > left[1]


def stop_answered(frame: dict) -> bool:
    """True when `frame` ends the wait of a `power stop` the hub took: the machine is stopped, or no drive is driven to stop (released `off`, or
    the motor supply switched off): the board refuses a Stop there ("not while off") and the state never becomes `stopped`."""
    return frame["host"]["power"]["state"] in ("stopped", "off") or frame.get("motor_supply") == "off"
