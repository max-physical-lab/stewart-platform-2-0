"""The `runs` verb: the recorded runs' catalogue on the served machine (`{type: runs, action: list|delete}`). `list` is told to the asking page
(`{type: runs, to, runs}`); `delete` moves a bundle to the trash (host/served/runbundle.py: never an unlink), makes the replay page's list again and tells every
page the new catalogue. A run being recorded is not in the folder yet, and its name is refused."""

from __future__ import annotations

from . import runbundle


def verb(live, page, msg: dict) -> None:
    action = msg.get("action")
    if action == "list":
        live._out({"type": "runs", "to": page, "runs": runbundle.listing()})
    elif action == "delete":
        delete(live, str(msg.get("name")))
    else:
        raise ValueError(f"runs {action!r}: list or delete")


def delete(live, name: str) -> None:
    from .tape_export import reindex  # lazy: its IK and FK are no work for the served machine's start

    busy = {r.name for r in (live.session_rec, live.recording) if r is not None}
    if name in busy:
        raise ValueError(f"runs delete: {name} is being recorded")
    try:
        runbundle.trash(name)
    except FileNotFoundError as e:
        raise ValueError(f"runs delete: {e}") from e
    reindex()
    live._out({"type": "runs", "runs": runbundle.listing(), "deleted": name})
