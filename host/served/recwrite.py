"""The files of a recording, written: the tape (sp2.tape/1, the record) and the replay page's hwc.run/1 document exported from it. Runs in the
run-files child (host/served/runfiles.py); what a recording taps while it runs is host/served/realrecord.py's."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from host.served import runbundle
from host.tapes import tape
from host.tapes.jsonsafe import json_safe
from host.tapes.runlog import RunLog
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run

# The export loads MuJoCo through host/served/tape_export.py (its IK and its frame solver): it is imported where it runs (make), so the real
# machine's process imports this module without the simulator.

TAPE_OWNED = (
    *tape.PROVENANCE_KEYS,
    "rate",
    "ended",
    "loop",
)  # written at the header's top level or the end line, not in `meta`


def make(
    run: RunLog,
    trim: object,
    name: str,
    label: str,
    meta: Mapping[str, Any],
    out: str,
    sent: Sequence[object] | None = None,
    tapes: str | None = None,
    events: Sequence[dict] | None = None,
    events_dropped: int = 0,
) -> dict[str, object]:
    """The recording's files, made in the run-files child (RunFiles.make; `meta.kind` is the tape's run kind: script, or session): the tape (the record: an exclusive write, a name
    taken is a FileExistsError), then the hwc.run/1 document exported from it (host/served/tape_export.py export; the run list, index JSON,
    made again) -> {name, path, samples}. The header's provenance (tape.PROVENANCE_KEYS) comes from the tape's builder; its calibration_sha
    is the one ServedRecording.attach read when the run began (meta), not the file at write time. `out` and `tapes` (default: this process's paths.tapes_dir()) are the
    session's folders, passed in: the child's environment is the hub's at its start, not the session's (2026-11-30: a test's
    SP2_STATE_DIR set later sent its tape elsewhere and the recording never came)."""
    from host.served.tape_export import export  # lazy: keeps host.server startup unchanged

    out_dir = Path(out)
    tpath = runbundle.tape_file(name, None if tapes is None else Path(tapes))
    if tpath.exists():  # (the writer refuses its own file; this refuses one of the same name from before MCAP too)
        raise FileExistsError(f"{tpath}: a recording of that name is there")
    tpath.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    # each key once: the provenance keys go to tape.header's top level, `ended` and `loop` to the end line, the rest of the recording's meta
    # to the header's `meta` (tape.run_meta reads it back; the export composes the document's meta from all three)
    run_meta = {k: v for k, v in meta.items() if k not in TAPE_OWNED}
    if (
        str(meta.get("machine", "")).split(":")[0] == "emu"
    ):  # a simulated machine: its camera frames are the virtual camera's, made here (host/served/simcam.py)
        from host.served.simcam import virtual_frames  # lazy: its FK and camera model load in the worker

        run, run_meta["camera"] = virtual_frames(run)
    run_meta = json_safe(run_meta)
    hdr = tape.header(
        str(meta.get("kind", "script")),
        channels=SCRIPT_CHANNELS,
        machine=meta["machine"],
        scale=None,
        hz=meta.get("rate"),
        fw=meta.get("fw"),
        cfg=meta.get("cfg"),
        calibration_sha=meta.get("calibration_sha"),
        rig=meta.get("rig"),
        name=name,
        label=label,
        meta=run_meta,
    )
    write_run(
        tpath,
        hdr,
        run,
        trim=trim,
        loop=json_safe(meta.get("loop")),
        ended=meta.get("ended"),
        sent=sent,
        events=events,
        events_dropped=events_dropped,
    )
    res = export(tpath, out_dir, name)
    return {"name": name, "path": res["path"], "samples": res["samples"], "tracking": res["tracking"]}
