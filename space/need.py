"""A probe's stop and its need (space/probe.py): the need is computed only for
a stop that is reported."""

from __future__ import annotations


class Later:
    """A stop's need, base + d less the trees' bound over all their leaf pairs
    (nbtree.need, on the certificates' trees: space/drift.py least_later; not
    the first short one, which decides the verdict): ~10 ms, and a bisection
    drops all its stops but the last, so it is computed when the stop is
    reported (finish)."""

    __slots__ = ("plus", "low")

    def __init__(self, plus, low):
        self.plus, self.low = plus, low

    def __call__(self) -> float:
        return self.plus - self.low()


def finish(stop):
    """A stop as reported: its need computed -> stop (in place)."""
    if stop and isinstance(stop.get("need"), Later):
        stop["need"] = stop["need"]()
    return stop
