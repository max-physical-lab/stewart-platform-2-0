"""`python -m host.server --check [--machine M] [--camera C]`: would this checkout serve? The deploy runs it in the staged directory before the
symlink moves (deploy/deploy-felix.sh step 5), so a broken build never replaces a working one.

Checks, in order: the session's code imports (host.served.reallive); the served rig reads (core/rig.py) and SP2_RIG names one
(host/session/machsel.py rig_kind); the camera spec is one the machine can have (host/served/realsensor.py check_spec, the run path's own check);
no asset is stale (source/assetsfresh.py refusals: the one freshness judgement); real only, the calibration passes the start gate with
the same rig the hub gates with (host/session/machsel.py `gate`, at host/paths.calibration_path()); the state dir is writable; the endpoint table
parses. It never opens a serial port and never builds a session: a real check is safe while another process owns the G474."""

from __future__ import annotations

import importlib
import os

from core import paths
from core.rig import rig_of
from host.rules import robotjson
from host.served.realsensor import check_spec as check_camera


def check(spec, camera: str = "none") -> dict:
    """{"ok", "problems": [str], "facts": {...}}: ok when there is no problem."""
    from host.session import machsel  # (imports the served machine: only the real check needs it)

    problems: list[str] = []
    facts: dict = {"machine": str(spec), "state_dir": str(paths.state_dir())}
    module = "host.served.reallive"
    try:
        importlib.import_module(module)
    except Exception as e:  # noqa: BLE001 any import failure is the answer
        problems.append(f"{module} does not import: {type(e).__name__}: {e}")
    try:
        facts["rig"] = machsel.rig_kind()
    except ValueError as e:
        problems.append(str(e))
    try:
        check_camera(camera, spec.kind)
        facts["camera"] = camera
    except ValueError as e:
        problems.append(str(e))
    rig = None
    try:
        rig = rig_of()  # the same read the hub gates with (host/served/realsession.py open)
        facts["robot_hash"] = robotjson.robot_hash(rig)
    except (OSError, ValueError) as e:
        problems.append(f"{paths.rig_json()} does not read ({e}): run `npm run assets`")
    try:
        from source import assetsfresh  # lazy: importing source installs its recorder

        stale = assetsfresh.refusals()
    except Exception as e:  # noqa: BLE001 a check that crashes is a problem line, not a pass
        stale = [f"the freshness check does not run: {type(e).__name__}: {e}"]
    problems += [f"stale asset: {ln.strip()} (deploy with --build-assets)" for ln in stale]
    if spec.kind == "real":
        try:
            machsel.gate(spec, paths.calibration_path(), rig=rig)  # the geometry gate, with the rig the hub runs on (rig None: the rig problem above)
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
