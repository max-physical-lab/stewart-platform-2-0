"""The study's inputs and outputs: the frozen records as host/cal/geomfit.py rows, the early captures (pilot, rep: several frames of
detections and encoder reads before and after) turned into the same rows, the stores they were taken in, the JSON files out."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from host.cal import geomfit as GF

from . import DATA

SCAN = "scan-*.jsonl"  # a record's controlled scans: one leg's load swept through its change (geom-1201d)
MIN_DETS, COVER = 5, 0.6  # a capture needs this many frames of >= 20 corners; a corner seen in this share of them is kept


def records(recs, data: Path = DATA) -> list[Path]:
    return [data / "records" / r for r in recs]


def ruler(data: Path = DATA) -> dict:
    """The user's plate gap at home (bench/results/2026-12-01-geomid/records/ruler-1201.json): host/cal/geomfit.py's ruler reference."""
    return json.loads((data / "records" / "ruler-1201.json").read_text())


def store(data: Path = DATA) -> dict:
    """The store the four records were taken in (rev 88)."""
    return json.loads((data / "start-calibration.json").read_text())


def rows_of(dirs: list[Path], scans: bool = True) -> list[dict]:
    """Every record's stills, then (scans) its scan steps tagged scan; only those with MIN_CORNERS."""
    _, rows, _ = GF.load(dirs)
    if scans:
        for d in dirs:
            rev = json.loads((d / "stills.jsonl").read_text().splitlines()[0])["header"].get("rev")  # (its stills' encoder frame)
            for f in sorted(d.glob(SCAN)):
                rows += [{**json.loads(x), "tag": "scan", "rec": d.name, "scan": f.stem, "rev": rev} for x in f.read_text().splitlines() if x.strip()]
    return [r for r in rows if len(r.get("ids", [])) >= GF.MIN_CORNERS]


def capture_row(r: dict, tag: str, rec: str) -> dict | None:
    """An early capture as a row: each corner's median pixel over the frames that saw it in COVER of them, the encoders the mean of
    the reads before and after. None: fewer than MIN_DETS frames."""
    dets = [d for d in r["dets"] if len(d["ids"]) >= 20]
    if len(dets) < MIN_DETS:
        return None
    acc: dict[int, list] = {}
    for d in dets:
        for i, p in zip(d["ids"], d["px"], strict=True):
            acc.setdefault(int(i), []).append(p)
    ids = sorted(i for i, v in acc.items() if len(v) >= COVER * len(dets))
    px = [np.median(np.asarray(acc[i], float), 0).tolist() for i in ids]
    q = ((np.asarray(r["q1"], float) + np.asarray(r["q2"], float)) / 2).tolist()
    return {"k": r["k"], "tag": tag, "rec": rec, "q": q, "ids": ids, "px": px, "target": r.get("pose")}


def captures(name: str, file: str, tags: str, data: Path = DATA) -> tuple[list[dict], dict]:
    """(rows, the store it was taken in) of an early capture record (records/<name>: pilot-1201, rep-1201)."""
    d = data / "records" / name
    tg = json.loads((d / tags).read_text())
    raw = [json.loads(x) for x in (d / file).read_text().splitlines() if x.strip()]
    rows = [row for r in raw if (row := capture_row(r, tg[r["k"]], name)) is not None]
    return rows, json.loads((d / "calibration.json").read_text())


def out(name: str, data: Path = DATA) -> Path:
    p = data / "study" / f"{name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def write(name: str, doc: dict, data: Path = DATA) -> Path:
    p = out(name, data)
    p.write_text(json.dumps(doc, indent=1))
    return p


def read(name: str, data: Path = DATA) -> dict:
    return json.loads((data / "study" / f"{name}.json").read_text())


def values_json(values: dict) -> dict:
    return {o: {b: np.asarray(v, float).tolist() for b, v in bl.items()} for o, bl in values.items()}


def values_of(doc: dict) -> dict:
    return {o: {b: np.asarray(v, float) for b, v in bl.items()} for o, bl in doc.items()}
