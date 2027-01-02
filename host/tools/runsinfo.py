"""GET /api/runs (sp2.runs/1): this hub's recorded runs, as the routines page's data view lists them (hwc.serve.runs): `kind` the machine this
hub serves (emu | real: the label every run of this hub carries, only here and in the data views), `runs` the bundles' catalogue lines newest
first (host/served/runbundle.py listing: name, label, kind of run, how it ended, duration, sizes, the routine it played and its amp).

A sibling hub's page reads it with its own Origin (hwc.serve.access: a sibling's GET answer is readable), so one page lists both machines' data
without either hub holding the other's. The `runs` verb (host/served/realruns.py) tells the same catalogue over the socket."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from aiohttp import web
from hwc.serve import runs as hwcruns

from host.served import runbundle

SCHEMA = "sp2.runs/1"


def handler(kind: str) -> Callable[[web.Request], Awaitable[web.Response]]:
    return hwcruns.catalogue_handler(SCHEMA, kind, runbundle.listing)
