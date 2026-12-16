"""host/tools/deploygate.py (hwc.ops.deploygate with this project's `camd` rule): may a service be (re)started now? Real is refused only with its drives known on; a power state that is
not known (no answer, a failed launchd query, an answer without `energized`) passes under its own code; a person overrides only with a reason."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from core import paths
from tests.deploy_harness import ops_sh
from hwc.ops import deploygate as gate

from host.tools import deployinfo, deploygate
from host.tools.deploygate import NOT_LOADED, PID, QUERY_FAILED, verdict

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"

OFF6, ON6 = ["off"] * 6, ["on"] * 6


def info(state, drives):  # the hub's answer: its power, and the one predicate it serves
    return {"power": {"state": state, "drives": drives}, "energized": deployinfo.energized(state, drives)}


NONE = (NOT_LOADED, None)


@pytest.mark.parametrize(
    ("svc", "inf", "label", "ok", "code"),
    [
        ("sim", None, None, True, "ok"),
        ("sim", info("on", ON6), (PID, 12), True, "ok"),
        ("real", None, NONE, True, "no_owner"),
        ("real", None, (PID, 4242), True, "owner_unreachable"),
        ("real", None, (QUERY_FAILED, None), True, "query_failed"),
        ("real", info("off", OFF6), (PID, 4242), True, "ok"),
        ("real", info("fault", OFF6), NONE, True, "ok"),
        ("real", info("fault", ["off"] * 5 + ["on"]), NONE, False, "drives_on"),
        ("real", info("on", ON6), NONE, False, "drives_on"),
        ("real", info("stopped", ON6), NONE, False, "drives_on"),
        ("real", info("enabling", OFF6), NONE, False, "drives_on"),
        (
            "real",
            info("fault", ["off", "tripped"] + ["off"] * 4),
            NONE,
            False,
            "drives_on",
        ),  # a tripped leg is running (fw_power.c)
        (
            "real",
            {"power": {"state": "off", "drives": OFF6}},
            NONE,
            True,
            "unknown_power",
        ),  # no `energized`: not known, passes under its code
        ("real", {}, NONE, True, "unknown_power"),
        ("camd", None, None, True, "ok"),
        ("camd", {"camera_in_use": True}, None, False, "camera_in_use"),
        ("nope", None, None, False, "unknown_service"),
    ],
)
def test_verdict_table(svc, inf, label, ok, code):
    assert verdict(inf, svc, None, label)[:2] == (ok, code)


def test_an_unknown_power_state_passes_under_its_own_code():
    ok, code, msg = verdict(None, "real", None, (QUERY_FAILED, None))
    assert (ok, code) == (True, "query_failed") and "did not say" in msg
    assert verdict(None, "real", None, (PID, 9))[:2] == (True, "owner_unreachable")  # a pid is a different code
    assert verdict(None, "real", None, NONE)[:2] == (True, "no_owner")


def test_only_drives_known_on_refuse_and_a_reason_overrides(monkeypatch, capsys):
    monkeypatch.setattr(gate, "fetch", lambda url, timeout=3.0: None)
    for label, code in (((PID, 777), "owner_unreachable"), ((QUERY_FAILED, None), "query_failed"), (NONE, "no_owner")):
        monkeypatch.setattr(gate, "label_state", lambda label, got=label: got)
        assert deploygate.main(["real"]) == deploygate.OK
        assert f'"{code}"' in capsys.readouterr().out
    monkeypatch.setattr(gate, "fetch", lambda url, timeout=3.0: info("on", ON6))
    assert deploygate.main(["real"]) == deploygate.REFUSED
    assert deploygate.main(["real", "--force-human", "at the machine"]) == deploygate.OK


def test_force_human_logged_reason_required(monkeypatch, capsys):
    ok, code, msg = verdict(info("on", ON6), "real", "Max at the bench: drives verified off by hand", None)
    assert ok and code == "forced:drives_on" and "Max at the bench" in msg
    assert verdict(info("on", ON6), "real", "   ", None)[:2] == (False, "drives_on")
    assert verdict(info("off", OFF6), "real", "x", None)[1] == "ok"  # nothing to override: not logged as forced
    monkeypatch.setattr(gate, "fetch", lambda url, timeout=3.0: info("on", ON6))
    assert deploygate.main(["real", "--force-human", "checked at the machine"]) == deploygate.OK
    assert "forced:drives_on" in capsys.readouterr().out


def _launchctl(monkeypatch, rc=0, out="", err="", raises=None):
    def run(*a, **k):
        if raises:
            raise raises
        return subprocess.CompletedProcess(a, rc, out, err)

    monkeypatch.setattr(subprocess, "run", run)  # (the one module object hwc.ops.deploygate calls)
    return gate.label_state("com.stewart2.real")


def test_label_state_running_pid(monkeypatch):
    assert _launchctl(
        monkeypatch, 0, "com.stewart2.real = {\n\tactive count = 1\n\tpid = 5150\n\tstate = running\n}"
    ) == (PID, 5150)


def test_label_state_not_loaded_only_on_launchctls_own_rc_and_text(monkeypatch):
    assert _launchctl(monkeypatch, 113, "", 'Could not find service "com.stewart2.real" in domain for uid: 501') == NONE


@pytest.mark.parametrize(
    "kw",
    [
        dict(rc=0, out="com.stewart2.real = {\n\tstate = not running\n}"),  # loaded, no pid line: not a known state
        dict(rc=113, err="something else"),  # the rc alone is not enough
        dict(rc=1, err="Could not find service"),  # the text alone is not enough
        dict(rc=3, err=""),
        dict(raises=subprocess.TimeoutExpired("launchctl", 10)),
        dict(raises=OSError("no launchctl")),
    ],
)
def test_label_state_anything_else_is_a_failed_query(monkeypatch, kw):
    assert _launchctl(monkeypatch, **kw) == (QUERY_FAILED, None)


def test_the_gate_names_are_the_names_the_ops_table_gives_the_shell():
    """One table, two readers: the shell's ops_services (hwc's deploy.sh, service-host.sh, hwc/ops/sh/install.sh) and the gate's argparse choices."""
    sh = (
        subprocess.run(
            ["sh", "-c", f'. "{ops_sh()}/ops-lib.sh"; ops_services'],
            env={**os.environ, "HWC_OPS_FILE": str(DEPLOY / "ops.json")},
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .split("|")
    )
    choices = next(a.choices for a in deploygate.parser()._actions if a.dest == "svc")
    assert tuple(sh) == tuple(choices or ()) == paths.deployable() == ("sim", "real", "camd")


def test_every_gated_name_has_a_rule():
    for svc in paths.deployable():
        assert verdict(None, svc, None, None)[1] != "no_rule", svc


def test_a_name_outside_the_table_is_refused_by_argparse():
    with pytest.raises(SystemExit) as e:
        deploygate.main(["bogus"])
    assert e.value.code == deploygate.REFUSED
    assert verdict(None, "bogus", None, None)[:2] == (False, "unknown_service")


def test_a_labelled_service_without_a_rule_is_refused_not_a_keyerror(monkeypatch, tmp_path, capsys):
    table = json.loads((DEPLOY / "ops.json").read_text())
    table["services"]["spare"] = {"host": "felix", "port": 8752, "bind": "loopback", "label": "com.stewart2.spare"}
    path = tmp_path / "ops.json"
    path.write_text(json.dumps(table))
    monkeypatch.setenv("SP2_ENDPOINTS", str(path))
    paths.endpoints.cache_clear()
    try:
        monkeypatch.setattr(gate, "fetch", lambda url, timeout=3.0: None)
        monkeypatch.setattr(gate, "label_state", lambda label: (deploygate.NOT_LOADED, None))
        assert "spare" in paths.deployable()
        assert deploygate.main(["spare"]) == deploygate.REFUSED
        assert '"no_rule"' in capsys.readouterr().out
    finally:
        paths.endpoints.cache_clear()
