"""host/deploygate.py: may a service be (re)started now? Real only with its drives off; an owner that holds the label but does not
answer is refused; a person overrides only with a reason."""

import json
import subprocess
from pathlib import Path

import pytest

from core import paths
from host import deploygate
from host.deploygate import verdict

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"

OFF6, ON6 = ["off"] * 6, ["on"] * 6


def info(state, drives):
    return {"power": {"state": state, "drives": drives}}


@pytest.mark.parametrize(("svc", "inf", "pid", "ok", "code"), [
    ("sim", None, None, True, "ok"),
    ("sim", info("on", ON6), 12, True, "ok"),
    ("real", None, None, True, "no_owner"),
    ("real", None, 4242, False, "owner_unreachable"),
    ("real", info("off", OFF6), 4242, True, "ok"),
    ("real", info("fault", OFF6), None, True, "ok"),
    ("real", info("fault", ["off"] * 5 + ["on"]), None, False, "drives_on"),
    ("real", info("on", ON6), None, False, "drives_on"),
    ("real", info("stopped", ON6), None, False, "drives_on"),
    ("real", info("enabling", OFF6), None, False, "drives_on"),
    ("real", {}, None, False, "drives_on"),
    ("camd", None, None, True, "ok"),
    ("camd", {"camera_in_use": True}, None, False, "camera_in_use"),
    ("nope", None, None, False, "unknown_service"),
])
def test_verdict_table(svc, inf, pid, ok, code):
    assert verdict(inf, svc, None, pid)[:2] == (ok, code)


def test_unreachable_owner_refuses(monkeypatch, capsys):
    monkeypatch.setattr(deploygate, "fetch", lambda url, timeout=3.0: None)
    monkeypatch.setattr(deploygate, "label_pid", lambda label: 777)
    assert deploygate.main(["real"]) == deploygate.UNREACHABLE
    assert '"owner_unreachable"' in capsys.readouterr().out
    monkeypatch.setattr(deploygate, "label_pid", lambda label: None)
    assert deploygate.main(["real"]) == deploygate.OK
    monkeypatch.setattr(deploygate, "fetch", lambda url, timeout=3.0: info("on", ON6))
    assert deploygate.main(["real"]) == deploygate.REFUSED


def test_force_human_logged_reason_required(monkeypatch, capsys):
    ok, code, msg = verdict(info("on", ON6), "real", "Max at the bench: drives verified off by hand", None)
    assert ok and code == "forced:drives_on" and "Max at the bench" in msg
    assert verdict(info("on", ON6), "real", "   ", None)[:2] == (False, "drives_on")
    assert verdict(info("off", OFF6), "real", "x", None)[1] == "ok"  # nothing to override: not logged as forced
    monkeypatch.setattr(deploygate, "fetch", lambda url, timeout=3.0: info("on", ON6))
    assert deploygate.main(["real", "--force-human", "checked at the machine"]) == deploygate.OK
    assert "forced:drives_on" in capsys.readouterr().out


def test_label_pid_parses_launchctl(monkeypatch):
    class R:
        stdout = "com.stewart2.real = {\n\tactive count = 1\n\tpid = 5150\n\tstate = running\n}"
    monkeypatch.setattr(deploygate.subprocess, "run", lambda *a, **k: R())
    assert deploygate.label_pid("com.stewart2.real") == 5150
    R.stdout = "com.stewart2.real = {\n\tstate = not running\n}"
    assert deploygate.label_pid("com.stewart2.real") is None


def test_the_gate_names_are_the_names_endpoints_sh_accepts():
    """One table, two readers: the shell's sp2_services (deploy-felix.sh, sp2-host.sh, install.sh) and the gate's argparse choices."""
    sh = subprocess.run(["sh", "-c", f'. "{DEPLOY}/endpoints.sh"; sp2_services "{DEPLOY}/endpoints.json"'],
                        capture_output=True, text=True, check=True).stdout.strip().split("|")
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
    table = json.loads((DEPLOY / "endpoints.json").read_text())
    table["services"]["spare"] = {"host": "felix", "port": 8752, "bind": "loopback", "label": "com.stewart2.spare"}
    path = tmp_path / "endpoints.json"
    path.write_text(json.dumps(table))
    monkeypatch.setenv("SP2_ENDPOINTS", str(path))
    paths.endpoints.cache_clear()
    try:
        monkeypatch.setattr(deploygate, "fetch", lambda url, timeout=3.0: None)
        monkeypatch.setattr(deploygate, "label_pid", lambda label: None)
        assert "spare" in paths.deployable()
        assert deploygate.main(["spare"]) == deploygate.REFUSED
        assert '"no_rule"' in capsys.readouterr().out
    finally:
        paths.endpoints.cache_clear()
