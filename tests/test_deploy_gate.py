"""host/deploygate.py: may a service be (re)started now? Real only with its drives off; an owner that holds the label but does not
answer is refused; a person overrides only with a reason."""

import pytest

from host import deploygate
from host.deploygate import verdict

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
