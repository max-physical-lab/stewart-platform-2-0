"""Where things live and who listens where: the one place for state paths and the endpoint table (deploy/endpoints.json, sp2.endpoints/1).

stdlib only, nothing created at import (callers mkdir what they write): the shell tools, camd and the real-machine path all import it.
No SP2_STATE_DIR -> ROOT/design/out, so every *_dir() is today's path; felix sets it to ~/sp2-state."""

import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"  # the built assets: the plant, the hub and the judge read them
FW_G474 = ROOT / "firmware" / "g474"  # the G474 firmware tree: the simulated core is built from it (host/emu/lib.py), the delivery reads its sources
LOOPBACK = "127.0.0.1"
RECORD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")  # a record's name: the stem of its file under a folder


def state_dir() -> Path:
    """SP2_STATE_DIR (~ expanded: a launchd plist does not) must be absolute, or a cwd-relative state tree would appear."""
    raw = os.environ.get("SP2_STATE_DIR")
    if not raw:
        return ROOT / "design" / "out"
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError(f"SP2_STATE_DIR={raw!r} is not an absolute path")
    return p


def calibration_path() -> Path:
    """SP2_CALIBRATION, else <state>/calibration.json. host.cal.calib.default_path() resolves through here."""
    return Path(os.environ.get("SP2_CALIBRATION") or state_dir() / "calibration.json")


def identified_path() -> Path:
    """SP2_IDENTIFIED, else <state>/identified.json: the identified legs the simulated machine is built on (host/emu/geomsim.py)."""
    return Path(os.environ.get("SP2_IDENTIFIED") or state_dir() / "identified.json")


def tapes_dir() -> Path:
    return state_dir() / "tapes"


def links_dir() -> Path:
    return state_dir() / "links"


def runs_dir() -> Path:
    return state_dir() / "runs"


def routines_dir() -> Path:
    """SP2_ROUTINES_DIR, else <state>/routines: the saved routines (host/routines/store.py). Absolute like SP2_STATE_DIR; a hub may point at another
    hub's tree so two hubs see one set (the deployment's choice: felix's SIM and REAL are meant to point at the real hub's, which the backup covers; until sim.env and real.env set it each hub keeps its own)."""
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


@lru_cache(maxsize=1)
def endpoints() -> dict:
    """The table. SP2_ENDPOINTS points at another file (tests only); tests call endpoints.cache_clear() after changing it."""
    path = Path(os.environ.get("SP2_ENDPOINTS") or ROOT / "deploy" / "endpoints.json")
    table = json.loads(path.read_text())
    if table.get("schema") != "sp2.endpoints/1":
        raise ValueError(f"{path}: schema {table.get('schema')!r}, expected 'sp2.endpoints/1'")
    return table


def _service(name: str) -> dict:
    try:
        return endpoints()["services"][name]
    except KeyError:
        raise KeyError(f"no service {name!r} in the endpoint table (have: {', '.join(endpoints()['services'])})") from None


def deployable() -> tuple[str, ...]:
    """The names deploy/endpoints.sh accepts (sp2_services): the services with a launchd label, in table order. Its jq test is
    truthiness, where only null and false are false: the same test here."""

    def has_label(s: dict) -> bool:
        return s.get("label") is not None and s.get("label") is not False

    return tuple(n for n, s in endpoints()["services"].items() if has_label(s))


def port(service: str) -> int:
    return int(_service(service)["port"])


def bind_addr(service: str) -> str:
    """What the server binds: loopback -> 127.0.0.1; tailnet -> its host's tailnet ip (so it must run on that host)."""
    s = _service(service)
    if s["bind"] == "loopback":
        return LOOPBACK
    if s["host"] not in endpoints()["hosts"]:
        raise ValueError(f"service {service!r}: host {s['host']!r} has no tailnet ip, so bind 'tailnet' is impossible")
    return endpoints()["hosts"][s["host"]]["ip"]


def url(service: str) -> str:
    return f"http://{bind_addr(service)}:{port(service)}"


def ssh(host: str) -> str:
    try:
        return endpoints()["hosts"][host]["ssh"]
    except KeyError:
        raise KeyError(f"no host {host!r} in the endpoint table (have: {', '.join(endpoints()['hosts'])})") from None


def table() -> str:
    rows = [f"{n:<10} {s['host']:<6} {s['bind']:<8} {url(n):<30} {s.get('page', '')}" for n, s in endpoints()["services"].items()]
    return "\n".join(rows)


def main(argv: list[str]) -> int:
    """python -m core.paths url sim | port camd | bind camd | ssh felix | state | table"""
    try:
        match argv:
            case ["url", s]:
                print(url(s))
            case ["port", s]:
                print(port(s))
            case ["bind", s]:
                print(bind_addr(s))
            case ["ssh", h]:
                print(ssh(h))
            case ["state"]:
                print(state_dir())
            case ["table"]:
                print(table())
            case _:
                print(main.__doc__, file=sys.stderr)
                return 2
    except (KeyError, OSError, ValueError) as e:
        print(e.args[0] if isinstance(e, KeyError) else e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
