"""One command sent to the G474 and the state it answers: the block FAN, LIGHT and MPWR share (host/machine/{fan,light,mpwr}.py).

The command takes the next seq and marks it waiting; a link that cannot carry it, or the G474 not answering, restores the mark and raises ValueError
with the verb's words. A `wire.Reply` is the G474's refusal (its words, prefixed with `who` unless they already start with `own`); any other type than the
one asked for is a bug of the firmware or the wire and is named."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, TypeVar

from host.link import wire
from host.base.linkvocab import LinkClosed
from host.base.linkvocab import LinkBusy, LinkError

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

S = TypeVar("S")


def ask(
    link: LinkCore,
    make: Callable[[int], object],
    expect: type[S],
    *,
    who: str,
    cmd: str,
    own: str,
    unanswered: Callable[[LinkError], str],
) -> S:
    """`make(seq)` is the command; `who` prefixes every error ("fan", "power motor"); `cmd` names it in the wrong-type error (FAN); `own` is the start of a
    refusal that already names the verb; `unanswered(e)` is the words for a G474 that did not answer (a firmware without the command, or a dead link)."""
    seq = link._next()
    link._mark_waiting(seq)
    try:
        link.write(make(seq))
        rep = link._await_answer(seq)
    except (LinkBusy, LinkClosed) as e:
        link._unmark_waiting(seq)
        raise ValueError(f"{who}: not sent ({e})") from e
    except LinkError as e:
        link._unmark_waiting(seq)
        raise ValueError(f"{who}: {unanswered(e)}") from e
    if isinstance(rep, wire.Reply):
        raise ValueError(rep.text if rep.text.startswith(own) else f"{who}: {rep.text}")
    if not isinstance(rep, expect):
        raise ValueError(f"{who}: the G474 answered a {cmd} with {type(rep).__name__}")
    return rep


def per_mille(level: float, top: int, who: str) -> int:
    """The wire's level for a page level 0-1 (`top` is the wire's full scale: per mille of the verb's window); ValueError outside 0-1."""
    if not 0.0 <= level <= 1.0:
        raise ValueError(f"{who}: level {level!r}: 0 <= level <= 1")
    return round(level * top)
