"""The deploy gate: may this service be (re)started now? deploy/deploy-felix.sh asks it before staging and again before the switch;
deploy/install.sh asks it before (re)loading com.stewart2.real. One gate, one form (docs/unify-plan 00 §5):

    uv run python -m host.deploygate <sim|real|camd> [--url U] [--force-human REASON]
    exit 0 ok | 2 refused | 3 refused: the owner holds the label but does not answer

A restart releases nothing by itself (the hub stops the drives on SIGTERM), but restarting a machine that is on, under a person's hand,
is the person's call: real is refused unless its /api/deploy says the drives are off (or faulted with all six off). A real owner that
does not answer while launchd shows its pid is not known to be safe: refused, and only a person at the machine overrides it
(`--force-human` with the reason, which the deploy log keeps). stdlib only."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

from core import paths

OK, REFUSED, UNREACHABLE = 0, 2, 3


def verdict(info: dict | None, svc: str, force_human: str | None, label_pid: int | None) -> tuple[bool, str, str]:
    """(ok, code, message). `info`: the real owner's /api/deploy, or None if it did not answer; `label_pid`: launchd's pid for its
    label, or None; `force_human`: a person's reason to override a refusal (an empty one is not a reason)."""
    ok, code, msg = _rule(info, svc, label_pid)
    if ok or force_human is None:
        return ok, code, msg
    if not force_human.strip():
        return False, code, f"{msg} (--force-human needs the reason, in words)"
    return True, f"forced:{code}", f"overridden by a person: {force_human.strip()} (was: {msg})"


def _rule(info: dict | None, svc: str, label_pid: int | None) -> tuple[bool, str, str]:
    """The names come from the table (paths.deployable); the policy per name is _RULES. A name the table has but no rule
    covers is refused (no_rule), never a KeyError: a new labelled service is refused until its policy is written."""
    if svc not in paths.deployable():
        return False, "unknown_service", f"no service {svc!r} with a launchd label in deploy/endpoints.json (have: {', '.join(paths.deployable())})"
    rule = _RULES.get(svc)
    if rule is None:
        return False, "no_rule", f"{svc!r} has a launchd label in deploy/endpoints.json but no gate rule in host/deploygate.py: refused"
    return rule(info, svc, label_pid)


def _sim(info: dict | None, svc: str, label_pid: int | None) -> tuple[bool, str, str]:
    return True, "ok", "the simulated machine: nothing physical to stop"


def _camd(info: dict | None, svc: str, label_pid: int | None) -> tuple[bool, str, str]:
    if info is not None and info.get("camera_in_use"):
        return False, "camera_in_use", "the real machine is running a mode that watches the ball: stop it first"
    return True, "ok", "the camera is not in use by the real machine"


def _real(info: dict | None, svc: str, label_pid: int | None) -> tuple[bool, str, str]:
    if info is None:
        if label_pid is not None:
            return False, "owner_unreachable", (f"com.stewart2.real runs (pid {label_pid}) but does not answer: a person must check at the "
                                                "machine that the drives are off, then deploy with --force-human '<reason>'")
        return True, "no_owner", "no real owner is running"
    power = info.get("power") or {}
    state, drives = power.get("state"), list(power.get("drives") or [])
    all_off = len(drives) == 6 and all(d == "off" for d in drives)
    if state == "off" or (state == "fault" and all_off):
        return True, "ok", f"the drives are off (state {state})"
    return False, "drives_on", f"the real machine is {state or 'unknown'} (drives {drives or '?'}): release it first"


_RULES = {"sim": _sim, "real": _real, "camd": _camd}  # the policy per name; the names themselves are the table's


def fetch(url: str, timeout: float = 3.0) -> dict | None:
    """The owner's /api/deploy, or None if it does not answer (refused, timed out, not JSON)."""
    try:
        with urllib.request.urlopen(f"{url}/api/deploy", timeout=timeout) as r:
            return json.loads(r.read())
    except (OSError, ValueError, urllib.error.URLError):
        return None


def label_pid(label: str) -> int | None:
    """launchd's pid for `label` in this user's domain (None: not loaded, or loaded and not running)."""
    try:
        out = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"^\s*pid = (\d+)", out, re.MULTILINE)
    return int(m.group(1)) if m else None


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m host.deploygate", description="May this service be (re)started now?")
    ap.add_argument("svc", choices=paths.deployable(), help="a service with a launchd label in deploy/endpoints.json")
    ap.add_argument("--url", default=None, help="the real owner's address (default: deploy/endpoints.json `real`)")
    ap.add_argument("--force-human", default=None, metavar="REASON", help="a person at the machine overrides a refusal (logged)")
    return ap


def main(argv: list[str]) -> int:
    a = parser().parse_args(argv)
    info = pid = None
    if a.svc != "sim":
        info = fetch(a.url or paths.url("real"))
        pid = label_pid(paths.endpoints()["services"]["real"]["label"]) if info is None else None
    ok, code, msg = verdict(info, a.svc, a.force_human, pid)
    print(json.dumps({"svc": a.svc, "ok": ok, "code": code, "msg": msg}))
    return OK if ok else UNREACHABLE if code == "owner_unreachable" else REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
