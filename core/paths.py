"""Where things live and who listens where: the one place for state paths and the endpoint table (deploy/ops.json, hwc.ops/1, the file the shell
tools read too; the questions over the table are hw-console's, hwc/ops/endpoints.py, and `python -m core.paths` is hwc.ops.ops_cli.run over it).

stdlib only (hwc.ops is too), nothing created at import (callers mkdir what they write): the shell tools, camd and the real-machine path all
import it. No SP2_STATE_DIR -> ROOT/design/out, so every *_dir() is today's path; felix sets it to ~/sp2-state."""

import contextlib
import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

from hwc import ops
from hwc.ops import config, endpoints as ep

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"  # the built assets: the plant, the hub and the judge read them
FW_G474 = (
    ROOT / "firmware" / "g474"
)  # the G474 firmware tree: the simulated core is built from it (hwc/motor/emu/lib.py), the delivery reads its sources
LOOPBACK = ep.LOOPBACK


def link_hwc_sources() -> None:
    """firmware/g474/{core,src} and rtcore/hwc (not in git) link to the C core, the board's HAL and the player's library in the installed
    hwc package, made for the environment that runs (a release's environment is outside its tree)."""
    from hwc.motor.fwcfg import CORE

    hwc = CORE.parent
    for link, target in (
        (FW_G474 / "core", CORE),
        (FW_G474 / "src", hwc / "hal"),
        (ROOT / "rtcore" / "hwc", hwc / "rtcore"),
    ):
        if link.is_dir() and not link.is_symlink():
            raise RuntimeError(f"{link} is a folder, not the link to hwc's sources: remove it")
        if link.resolve() != target:
            link.unlink(missing_ok=True)
            with contextlib.suppress(FileExistsError):  # another process linked it in between
                link.symlink_to(target, target_is_directory=True)


PREFIX = "SP2"  # this project's environment prefix (also the table's env_prefix)
RECORD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")  # a record's name: the stem of its file under a folder


def state_dir() -> Path:
    """SP2_STATE_DIR (~ expanded: a launchd plist does not) must be absolute, or a cwd-relative state tree would appear (hwc.ops.endpoints)."""
    return ep.state_dir({}, ROOT, PREFIX)


def calibration_path() -> Path:
    """SP2_CALIBRATION, else <state>/calibration.json. host.cal.calib.default_path() resolves through here."""
    return Path(os.environ.get("SP2_CALIBRATION") or state_dir() / "calibration.json")


def tapes_dir() -> Path:
    return state_dir() / "tapes"


def runs_dir() -> Path:
    return state_dir() / "runs"


def routines_dir() -> Path:
    """SP2_ROUTINES_DIR, else <state>/routines: the saved routines (hwc.serve.routines.store). Absolute like SP2_STATE_DIR. Every service of a deployment
    gets the same one (deploy/hooks/env.sh sets it to <state>/routines for each, the SIM hub's state being its own): one catalogue, whichever hub saved a
    routine (store.py keeps two hubs' writes apart)."""
    raw = os.environ.get("SP2_ROUTINES_DIR")
    if not raw:
        return state_dir() / "routines"
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError(f"SP2_ROUTINES_DIR={raw!r} is not an absolute path")
    return p


def board_dir() -> Path:
    return state_dir() / "board"


def logs_dir() -> Path:
    return state_dir() / "logs"


def run_dir() -> Path:
    """Volatile owner files and sockets (backup-excluded)."""
    return state_dir() / "run"


def out_dir(*parts: str) -> Path:
    """Report and simulation outputs (eval -o defaults, bring-up sim tree, validate and dry-run reports): state_dir()/<parts>,
    so felix's SP2_STATE_DIR moves them with everything else."""
    return state_dir().joinpath(*parts)


def imu_dir(name: str) -> Path:
    """One plate-IMU campaign's folder (host/analysis/imurec.py records it; imuana reads it): state_dir()/imu/<name>."""
    return out_dir("imu", name)


def rig_json() -> Path:
    """The served rig (a build product, never relocated by an environment variable): core/rig.py reads it."""
    return ASSETS / "rig.json"


def joint_limits_json() -> Path:
    """The swept joint ranges (space/limits_load.py from_assets reads them)."""
    return ASSETS / "joint_limits.json"


def hardware_json() -> Path:
    """The built-hardware overrides (cad/hardware.json: crank length and rest angle, twin/build.py and host/session/hostframe.py read it)."""
    return ROOT / "cad" / "hardware.json"


def delivery_json() -> Path:
    return ASSETS / "delivery.json"


def shell_env() -> dict[str, str]:
    """The environment for a shell that sources tools/plat.sh: this python's own hw-console shell tools (hwc/ops/sh), named first so the script need not
    search for them (tools/plat.sh looks in the cwd's checkout, which is not this one when a tool runs another checkout's job)."""
    return {**os.environ, "HWC_OPS_SH": str(ops.SH)}


@lru_cache(maxsize=1)
def endpoints() -> dict:
    """The table. SP2_ENDPOINTS points at another file (tests only); tests call endpoints.cache_clear() after changing it. An unreadable file
    raises OSError, one that is not JSON ValueError, a table of another schema ValueError."""
    path = Path(os.environ.get("SP2_ENDPOINTS") or ROOT / "deploy" / "ops.json")
    table = json.loads(path.read_text())
    if problems := config.check_ops(table):
        raise ValueError("\n".join(p.text(str(path)) for p in problems))
    return table


def wrong_release(root: Path = ROOT) -> str | None:
    """Why this process does not run the release deployed for its service (SP2_SERVICE, set by deploy/sp2-host.sh), or None: it does, or it was
    started by hand. A service restarted after another's deploy (the table's `post_deploy`: camd, after real) runs that one's release."""
    if not (service := os.environ.get("SP2_SERVICE")):
        return None
    table = endpoints()
    owner = next((name for name, row in table["services"].items() if row.get("post_deploy") == service), service)
    link = Path(table["deploy_dir"]).expanduser() / owner
    if link.resolve() == root.resolve():
        return None
    return f"{service} runs {root.resolve()}, not the deployed {link.resolve()} ({link}): restart it"


def deployable() -> tuple[str, ...]:
    """The names the deploy scripts accept (hwc ops_services): the services with a launchd label, in table order."""
    return ep.deployable(endpoints())


def port(service: str) -> int:
    return ep.port(endpoints(), service)


def bind_addr(service: str) -> str:
    """What the server binds: loopback -> 127.0.0.1; tailnet -> its host's tailnet ip (so it must run on that host)."""
    return ep.bind_addr(endpoints(), service)


def url(service: str) -> str:
    return ep.url(endpoints(), service)


def ssh(host: str) -> str:
    return ep.ssh(endpoints(), host)


def table() -> str:
    return ep.table(endpoints())


def main(argv: list[str]) -> int:
    """python -m core.paths url sim | port camd | bind camd | ssh felix | state | table (hwc.ops.ops_cli.run: exit 2 on a bad name or table)"""
    from hwc.ops import (
        ops_cli,
    )  # lazy: only the CLI uses it; a process that reads paths alone (the judge child) saves ~1 MB (#482, 12-11)

    try:
        # `state` needs no table (a shell tool asks it before any deploy file exists): the one answer, with an empty one
        return ops_cli.run(argv, {} if argv == ["state"] else endpoints(), ROOT, PREFIX, usage=main.__doc__ or "")
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
