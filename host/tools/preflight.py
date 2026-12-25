"""`python -m host.server --check [--machine M] [--camera C]`: would this checkout serve? The deploy runs it in the staged directory before the
symlink moves (deploy/deploy-felix.sh step 5), so a broken build never replaces a working one.

The runner and the checks every project has (the session's code imports, the state dir is writable, the endpoint table parses) are hw-console's,
hwc/ops/preflight.py. This module composes them with Stewart's, in this order: the session's code imports (host.served.reallive); the served rig reads
(core/rig.py) and SP2_RIG names one (host/session/machsel.py rig_kind); the camera spec is one the machine can have (host/served/realsensor.py
check_spec, the run path's own check); no asset is stale (source/assetsfresh.py refusals: the one freshness judgement); real only, the calibration
passes the start gate with the same rig the hub gates with (host/session/machsel.py `gate`, at host/paths.calibration_path()); the state dir is
writable and its files are of a format this version reads (core/stateformat.py); the endpoint table parses. It never opens a serial port and
never builds a session: a real check is safe while another process owns the G474."""

from __future__ import annotations

import sys

from hwc.ops import preflight

from core import paths, stateformat
from core.rig import rig_of
from host.rtclient import env as rtenv
from host.rules import robotjson
from host.served.realsensor import check_spec as check_camera

__all__ = ["check", "daemon_problems"]


def daemon_problems() -> list[str]:
    """#1303: the rtcore daemon is the only runner. A deploy whose checkout has no daemon for its key is refused here, with the command that
    builds and ships it (`jobdesk deploy-build <sha>`, which runs deploy/build-rtcore.sh --ship)."""
    b = rtenv.binary()
    return (
        []
        if b.present
        else [
            f"no rtcore daemon (the only runner): {rtenv.runner_reason(found=b)}. Build and ship it with `jobdesk deploy-build <sha>`"
        ]
    )


def _machine(spec, camera: str):
    """The checks that are this project's: its rig, camera, assets and (real) calibration."""

    def stewart(facts: dict) -> list[str]:
        from host.session import machsel  # (imports the served machine: only the real check needs it)

        problems: list[str] = daemon_problems()  # #1285: a missing daemon is refused, never a silent Python runner
        facts["runner"], facts["daemon"] = rtenv.runner(spec.kind)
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
                machsel.gate(
                    spec, paths.calibration_path(), rig=rig
                )  # the geometry gate, with the rig the hub runs on (rig None: the rig problem above)
            except machsel.MachineRefused as e:
                problems.append(str(e))
            facts["calibration"] = str(paths.calibration_path())
        return problems

    return stewart


def state_format(facts: dict) -> list[str]:
    facts["state_format"] = found = stateformat.found()
    if found <= stateformat.FORMAT:
        return []
    return [
        f"the state dir {paths.state_dir()} is of format {found}, written by a newer version; this one reads up to {stateformat.FORMAT} "
        f"and would read it wrong: deploy a version of format {found}"
    ]


def check(spec, camera: str = "none") -> dict:
    """{"ok", "problems": [str], "facts": {...}}: ok when there is no problem."""
    return preflight.run(
        [
            preflight.imports("host.served.reallive"),
            _machine(spec, camera),
            preflight.writable(paths.state_dir),
            state_format,
            preflight.table(paths.endpoints, "deploy/ops.json"),
        ],
        {"machine": str(spec), "state_dir": str(paths.state_dir())},
    )


# deploy/deploy-felix.sh --prepare-only runs the daemon check alone, before the prepare's slow steps.
if __name__ == "__main__":
    _problems = daemon_problems()
    if _problems:
        print("\n".join(_problems), file=sys.stderr)
    sys.exit(1 if _problems else 0)
