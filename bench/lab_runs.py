"""Bench recording lifecycle and read-only history."""
from __future__ import annotations

import json
import re
import gzip

from .bridge import Capture
from .lab_record import ROOT, Recording

RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}\Z")


def begin(rig, config: dict) -> Recording:
    cid = config["id"]
    rec = Recording({"kind": "oscillation", "config": config, "ratio": rig.ratio, "port": rig.port,
                     "drive": dict(rig.state.get(cid, {})), "zero_source": rig.zero_source.get(cid),
                     "unit_note": "config amplitude and center are output-shaft degrees; axis_unit records the operator's input unit",
                     "clock_note": "host monotonic ns and board us are independent; K is bridge enqueue, not CAN wire"})
    try:
        rec.cap = rig.br.capture(rec.emit)
    except BaseException:
        rec.finish(Capture(), "capture failed")
        raise
    rec.emit({"kind": "experiment_start", "config": config})
    return rec


def finish(rig, rec: Recording, status: str) -> None:
    rig.br.wait_sent(0.25)
    rec.emit({"kind": "experiment_end", "status": status})
    cap = rig.br.end_capture()
    rec.finish(cap, status)


def history(active_id: str | None = None) -> list[dict]:
    if not ROOT.exists():
        return []
    rows = []
    for path in sorted(ROOT.iterdir(), reverse=True):
        if not path.is_dir() or not RUN_ID.fullmatch(path.name):
            continue
        try:
            data = json.loads((path / "manifest.json").read_text())
            if data.get("id") == path.name:
                if data.get("status") == "running" and data["id"] != active_id:
                    data["status"] = "incomplete"
                    data["error"] = "recording did not finish"
                rows.append(data)
        except (OSError, ValueError):
            rows.append({"id": path.name, "status": "incomplete", "error": "manifest missing or invalid"})
        if len(rows) == 100:
            break
    return rows


def artifact(run_id: str, name: str):
    if not RUN_ID.fullmatch(run_id):
        return None
    files = {"raw": "raw/experiment.json.gz", "events": "events.jsonl.gz", "manifest": "manifest.json"}
    if name not in files:
        return None
    path = ROOT / run_id / files[name]
    return path if path.is_file() else None


def samples(run_id: str):
    path = artifact(run_id, "events")
    manifest = artifact(run_id, "manifest")
    if path is None or manifest is None:
        return None
    meta = json.loads(manifest.read_text())
    points = []
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("kind") in ("sample", "sample_gap"):
                points.append(event)
                if len(points) > 10000:
                    raise ValueError("too many samples")
    return {"manifest": meta, "samples": points}
