"""The generators: each turns a few parameters into a Script about home (host/rules/scriptmath.py), which host/routines/compile.py samples into a Routine.

A generator is a module with
  NAME      the name a page and a recipe use
  VERSION   an integer; raise it when the same parameters would make a different path
  DOC       one line of what it is
  SCHEMA    the parameters (host/routines/schema.py Param): kinds num, int, enum, vec6 and table, with units and limits
  build(p)  the Script of the validated parameters `p` (a ValueError for a combination the schema alone cannot judge); it starts at rest at
            home (the first row of a routine is zero)
  segments(p)  optional: (start, end) s of each part of the path its parameters name (a pose's move and dwell), for the predicted error of each
  f_max(p)  the fastest frequency in Hz the path contains (the spacing of its rows follows from it), or None for a path of moves

To add one: write that module and add it to GENERATORS below. Nothing else changes: the verb, the page's form (built from SCHEMA), the catalogue and
the stored format do not know generators by name, and tests/test_routine_generators.py runs every entry of GENERATORS through the same checks."""

from __future__ import annotations

from host.routines import schema
from host.routines.generators import brown, excite, sweep, waypoints, wave

GENERATORS = {g.NAME: g for g in (sweep, waypoints, brown, wave, excite)}
NOTES = {
    waypoints.NAME: waypoints.NOTE
}  # what `routines compile --help` says beside a generator's line (the pages' catalogue does not carry it)


def catalogue() -> list[dict]:
    """The generators as plain JSON (name, version, doc, parameters with their kinds and limits): what the hello message carries."""
    return [
        {"name": g.NAME, "version": g.VERSION, "doc": g.DOC, "params": schema.describe(g.SCHEMA)}
        for g in GENERATORS.values()
    ]
