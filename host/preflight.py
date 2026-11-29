"""`python -m host.server --check [--machine M]`: would this checkout serve? The deploy runs it in the staged directory before the
symlink moves (deploy/deploy-felix.sh step 5), so a broken build never replaces a working one.

Checks, in order: the session's code imports (host.live for sim, host.reallive for emu/real); rig.json reads; no asset is stale
(source.provenance.report(): a stale one names its rerun); real only, the calibration passes the start gate (host/machsel.py
`gate`, at host/paths.calibration_path()); the state dir is writable; the endpoint table parses. It never opens a serial port and
never builds a session: a real check is safe while another process owns the G474."""

from __future__ import annotations

import importlib
import json
import os

from . import paths
from .deployinfo import stale_assets


def check(spec, rig: str | None = None) -> dict:
    """{"ok", "problems": [str], "facts": {...}}: ok when there is no problem."""
    problems: list[str] = []
    facts: dict = {"machine": str(spec), "rig": rig or "platform", "state_dir": str(paths.state_dir())}
    module = "host.live" if spec.kind == "sim" else "host.reallive"
    try:
        importlib.import_module(module)
    except Exception as e:  # noqa: BLE001 — any import failure is the answer
        problems.append(f"{module} does not import: {type(e).__name__}: {e}")
    try:
        from . import robotjson  # noqa: PLC0415
        facts["robot_hash"] = robotjson.robot_hash(json.loads(paths.rig_json().read_text()))
    except (OSError, ValueError) as e:
        problems.append(f"{paths.rig_json()} does not read ({e}): run `npm run assets`")
    try:
        from source import provenance  # noqa: PLC0415
        stale = stale_assets(provenance.report())
    except Exception as e:  # noqa: BLE001
        stale = [f"the provenance does not read: {type(e).__name__}: {e}"]
    problems += [f"stale asset: {ln.strip()} (deploy with --build-assets)" for ln in stale]
    if spec.kind == "real":
        from . import machsel  # noqa: PLC0415
        try:
            machsel.gate(spec, paths.calibration_path())
        except machsel.MachineRefused as e:
            problems.append(str(e))
        facts["calibration"] = str(paths.calibration_path())
    problems += _writable()
    try:
        facts["services"] = sorted(paths.endpoints()["services"])
    except (OSError, ValueError, KeyError) as e:
        problems.append(f"deploy/endpoints.json does not parse: {e}")
    return {"ok": not problems, "problems": problems, "facts": facts}


def _writable() -> list[str]:
    d = paths.state_dir()
    probe = d / f".check-{os.getpid()}"
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe.write_text("")
        probe.unlink()
    except OSError as e:
        return [f"the state dir {d} is not writable: {e}"]
    return []
