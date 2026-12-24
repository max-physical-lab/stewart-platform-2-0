"""The `runs` verb: the recorded runs' catalogue on the served machine (`{type: runs, action: list|delete}`). `list` is told to the asking page
(`{type: runs, to, runs, routines}`: the routines' catalogue rides with it, host/served/routinebook.py); `delete` moves a bundle to the trash (host/served/runbundle.py: nothing is unlinked), has the replay page's list made again in
the run-files child (hwc parses every document of the folder: not on this thread) and tells every page the new catalogue. A run being recorded or written
is refused.
A delete asked with an `id` (host.client) is also answered to that page, `{type: runs, to, id, ok, data: {name}, runs, routines}`."""

from __future__ import annotations

from core import paths

from . import routinebook, runbundle


def verb(live, page, msg: dict) -> None:
    if msg.get("action") == "list":
        live._out(routinebook.message(page, msg.get("id") if isinstance(msg.get("id"), str) else None))
    else:  # (the verb table has these two rows)
        delete(live, page, msg)


def delete(live, page, msg: dict) -> None:
    from . import runfiles  # lazy: the run-files child's worker

    name = msg.get("name")

    if not isinstance(name, str) or not paths.RECORD_NAME.fullmatch(name):
        raise ValueError(f"runs delete: name {name!r}: a recording's name (letters, digits, '_', '.', '-')")
    if name in {r.name for r in (live.recs.session_rec, live.recs.recording) if r is not None} | live.recs.saving:
        raise ValueError(f"runs delete: {name} is being recorded or written")
    try:
        runbundle.trash(name)
    except (FileNotFoundError, OSError) as e:
        raise ValueError(f"runs delete: {e}") from e
    # (the asking command's own answer, at once: the move is the delete; the run-files child may be busy writing a recording for longer than its ask waits)
    if isinstance(mid := msg.get("id"), str):
        live._out({**routinebook.message(page, mid), "data": {"name": name}})

    def told(f) -> None:
        err = f.exception()
        live._out({**routinebook.message(), "deleted": name})  # (told either way: the files have moved)
        if err is not None:
            live._out(
                {
                    "type": "error",
                    "message": f"runs delete {name}: the replay page's list could not be made again ({type(err).__name__}: {err})",
                }
            )

    try:
        runfiles.runfiles_worker().call("reindex", str(paths.runs_dir())).add_done_callback(told)
    except Exception as e:  # noqa: BLE001 told with the run's name; the files have moved
        live._out({**routinebook.message(), "deleted": name})
        live._out(
            {
                "type": "error",
                "message": f"runs delete {name}: the replay page's list could not be made again ({type(e).__name__}: {e})",
            }
        )
