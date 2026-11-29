"""P1.10 switchover, staged (docs/unify-plan/10 §3.2 gates, §4 runbook): each gate checks its preconditions, runs its checks (the measured values
printed), prints PASS or FAIL, and on FAIL stops and prints the rollback. A gate that needs a human act prints the instruction and waits: the
runner never assumes it was done. `--continue STAGE` says that the human step is done, and the gate's checks run. Nothing destructive is run here:
the acts are printed for the operator (the agent only with the user's go-ahead, §3.1 rule 2).

    tools/p110.sh [--machine felix|emu] [--hub HUB] [--continue STAGE] [--state FILE] [--reset] [--felix-repo DIR]

Exit: 0 all gates PASS, 1 a gate FAILED (rollback printed), 3 waiting for a human act. `--machine emu` rehearses the whole runner against the
emulator (`--hub emu:<port>`): felix-only checks are SKIP there, and the emulator's own checks run.
"""

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Callable

from p110_gates import (CHECKS, FELIX, FELIX_DEPLOY, PRE, REPO, SNAP, STAGES, Check, Env, act_for, probe_checks, rollback_for, wants_human)

# ---- the loop: one pass, gates in order; PASS is recorded in the state file so a re-run resumes ----------------------------------------------


def load_state(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {}


def save_state(path: Path, st: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, indent=1))


def show(checks: list[Check], out) -> bool:
    all_ok = True
    for c in checks:
        tag = "SKIP" if c.ok is None else ("PASS" if c.ok else "FAIL")
        all_ok = all_ok and c.ok is not False
        print(f"    [{tag}] {c.name}: {c.measured}  (expected {c.expected})", file=out)
    return all_ok


def run(env: Env, st: dict, state_path: Path, continue_stage: str | None, out=sys.stdout) -> int:
    for name in STAGES:
        if st.get(name) in ("PASS", "SKIP"):
            continue
        print(f"== {name}  ({env.machine}, hub {env.hub})", file=out)
        try:
            pre = PRE[name](env) if name in PRE else []
            if pre:
                print("  preconditions", file=out)
                if not show(pre, out):
                    return fail(name, env, st, state_path, "a precondition FAILED", out)
            if name in ("H-P0-2",) and "snap" not in st:  # the reading and rev before the act (for the check and the rollback)
                st["snap"] = SNAP[name](env)
                save_state(state_path, st)
            if wants_human(name) and continue_stage != name:
                act = act_for(name, env, st)
                print(f"  YOU / ACT: {act or '(none)'}", file=out)
                print(f"  WAITING: when done, run `tools/p110.sh --machine {env.machine} --hub {env.hub} --continue {name}`", file=out)
                return 3
            checks = CHECKS[name](env, st)
        except Exception as e:  # noqa: BLE001 (a failed read is the gate's failure, with its rollback)
            return fail(name, env, st, state_path, f"error: {type(e).__name__}: {e}", out)
        print("  checks", file=out)
        if not show(checks, out):
            return fail(name, env, st, state_path, "a check FAILED", out)
        measured = [c for c in pre + checks if c.ok is not None]
        st[name] = "PASS" if measured else "SKIP"  # a gate with nothing measured here (felix-only on emu) is SKIP, never a silent PASS
        save_state(state_path, st)
        print(f"  {name}: {st[name]}" + ("" if measured else " (nothing measured on this machine)"), file=out)
    gates = [st.get(n) for n in STAGES]
    print(f"done: {gates.count('PASS')} PASS, {gates.count('SKIP')} SKIP"
          + ("" if "SKIP" not in gates else " (SKIP gates are felix-only: run them on felix)"), file=out)
    return 0


def fail(name: str, env: Env, st: dict, state_path: Path, why: str, out) -> int:
    st[name] = "FAIL"
    save_state(state_path, st)
    print(f"  {name}: FAIL ({why}). Stop here.", file=out)
    print(f"  ROLLBACK {name}: {rollback_for(name, env, st)}", file=out)
    return 1


# ---- transports: felix over ssh (the client runs in the felix repo), or the emulator's hub locally ------------------------------------------


def felix_exec() -> Callable[[str], tuple[int, str]]:
    def run_remote(cmd: str) -> tuple[int, str]:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", FELIX, cmd], capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout

    return run_remote


def hub_exec(machine: str, hub: str) -> Callable[[list[str]], dict]:
    def call(args: list[str]) -> dict:
        client = ["uv", "run", "python", "-m", "host.client", "--hub", hub, *args]
        if machine == "felix":
            cmd = f'cd "{FELIX_DEPLOY}" && ' + shlex.join(client)  # ~/deploy/real: the symlink to the checkout the hub runs from
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", FELIX, cmd], capture_output=True, text=True, timeout=180)
        else:
            r = subprocess.run(client, cwd=str(REPO), capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            raise RuntimeError(f"host.client {' '.join(args)}: rc {r.returncode}: {r.stderr.strip()[-200:]}")
        return json.loads(r.stdout)

    return call


def run_probe(env: Env, name: str, out=sys.stdout) -> int:
    """One probe, for a lane row: its checks printed with their measured values; exit 0 when every check passed, 1 when one failed (or the probe
    could not run), 2 when nothing could be measured here (a felix-only probe on the emulator, or the reverse)."""
    print(f"probe {name} ({env.machine}, hub {env.hub})", file=out)
    try:
        checks = probe_checks(env, name)
    except Exception as e:  # noqa: BLE001 (a probe that cannot run is a failure, with the reason)
        print(f"    [FAIL] {name}: error: {type(e).__name__}: {e}", file=out)
        return 1
    show(checks, out)
    if any(c.ok is False for c in checks):
        return 1
    return 2 if all(c.ok is None for c in checks) else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P1.10 switchover, staged (10 §3.2/§4)")
    ap.add_argument("--machine", choices=("felix", "emu"), default="felix")
    ap.add_argument("--hub", help="felix: real (default); emu: emu:<port> (required)")
    ap.add_argument("--continue", dest="cont", metavar="STAGE", choices=STAGES, help="the human act of STAGE is done: run its checks")
    ap.add_argument("--state", type=Path, help="state file (default: /tmp/p110-<machine>.json)")
    ap.add_argument("--probe", choices=("units", "keep"), help="run one probe alone (exit 0 PASS, 1 FAIL, 2 not run here): units | keep")
    ap.add_argument("--reset", action="store_true", help="forget the recorded PASSes")
    a = ap.parse_args(argv)
    if a.machine == "emu" and not (a.hub or "").startswith("emu:"):
        ap.error("--machine emu needs --hub emu:<port>")
    hub = a.hub or "real"
    state_path = a.state or Path(f"/tmp/p110-{a.machine}.json")
    if a.reset and state_path.exists():
        state_path.unlink()
    env = Env(a.machine, hub, FELIX_DEPLOY, felix_exec(), hub_exec(a.machine, hub))
    if a.probe:
        return run_probe(env, a.probe)
    print(f"p110: machine={a.machine} hub={hub} deploy={FELIX_DEPLOY} state={state_path}", flush=True)
    return run(env, load_state(state_path), state_path, a.cont)


if __name__ == "__main__":
    sys.exit(main())
