"""The routines' catalogue, as the page and the Recorder list it: every saved routine's document with what the run folder says about it
(`state` unrun | ran, how many runs, the newest). The state is derived from the runs' manifests at each call (host/served/runbundle.py listing),
never kept: a run moved to the trash puts its routine back to unrun, and a routine deleted leaves its runs listed as theirs.
The join key is the routine's id (its table's hash), not its name: a name can be reused after a delete."""

from __future__ import annotations

from core import paths
from host.routines import compiled, store

from . import runbundle


def runs_of(runs: list[dict]) -> dict[str, list[dict]]:
    """The runs of `runs` (newest first, as runbundle.listing gives them) by the id of the routine they played; a run of none is absent."""
    by_id: dict[str, list[dict]] = {}
    for r in runs:
        rt = r.get("routine")
        if isinstance(rt, dict) and isinstance(rt.get("id"), str):
            by_id.setdefault(rt["id"], []).append(r)
    return by_id


def described(doc: dict) -> dict:
    """`conditions`: the routine's stamped conditions in a line (host/routines/compiled.py brief), so a page and the CLI say why a Run of it is refused on a
    machine that is not the one it was compiled for. None for a document that could not be read."""
    return {} if "error" in doc else {"conditions": compiled.brief(doc.get("compiled"))}


def catalogue(runs: list[dict] | None = None) -> list[dict]:
    """Every routine of this hub's folder, newest first, each with `state`, `runs` (a count) and `last` ({name, at, ended} of its newest run, else null).
    A document that could not be read is listed with its `error` (store.listing)."""
    by_id = runs_of(runbundle.listing() if runs is None else runs)
    out = []
    for d in store.listing(paths.routines_dir()):
        rid = d.get("id")
        mine = by_id.get(rid, []) if "error" not in d and isinstance(rid, str) else []
        last = {"name": mine[0]["name"], "at": mine[0].get("at"), "ended": mine[0].get("ended")} if mine else None
        out.append({**d, **described(d), "state": "ran" if mine else "unrun", "runs": len(mine), "last": last})
    return out


def message(to=None, ask: str | None = None) -> dict:
    """The `runs` message: the run catalogue and the routines' (one listing of the runs folder serves both), told to page `to` or, with none, to every page.
    A page that asked with an `id` (host.client) gets it back with `ok`: the answer its ask waits for (host/client/api.py ask)."""
    runs = runbundle.listing()
    return {
        "type": "runs",
        **({"to": to} if to is not None else {}),
        **({"id": ask, "ok": True} if ask is not None else {}),
        "runs": runs,
        "routines": catalogue(runs),
    }
