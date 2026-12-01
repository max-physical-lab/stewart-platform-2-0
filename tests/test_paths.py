"""core/paths.py: today's paths by default, one env var moves them, and the endpoint table is well formed."""

import ipaddress
import json
import subprocess
import sys
from pathlib import Path

import pytest

from host.cal import calib
from core import paths

NAMES = ("tapes_dir", "links_dir", "runs_dir", "board_dir", "logs_dir", "run_dir")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("SP2_STATE_DIR", "SP2_CALIBRATION", "SP2_ENDPOINTS"):
        monkeypatch.delenv(k, raising=False)
    paths.endpoints.cache_clear()
    yield
    paths.endpoints.cache_clear()


def test_defaults_are_todays_paths():
    assert paths.runs_dir() == paths.ROOT / "design/out/runs"
    assert paths.calibration_path() == calib.PATH == calib.default_path()
    assert paths.state_dir() == paths.ROOT / "design/out"
    assert paths.rig_json() == paths.ROOT / "web/assets/rig.json"
    assert paths.out_dir("balance") == paths.ROOT / "design/out/balance"


def test_report_outputs_follow_state_dir(monkeypatch, tmp_path):
    """Eval and ident entry points write their default outputs under SP2_STATE_DIR (felix), not under the repo's design/out."""
    import importlib
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert paths.out_dir("balance") == tmp_path / "balance"
    # evals.sensing: the sim check is stubbed (its seconds are not what this checks); main() must write under the default -o
    sensing = importlib.import_module("evals.sensing")
    plots = importlib.import_module("evals.plots")
    zero = [0.0, 0.0]
    stub = {"seen": 1.0, "frame_rms": zero, "est_rms": zero, "vel_rms": zero, "latest_rms": zero, "speed_max": 0.0}
    monkeypatch.setattr(sensing, "check", lambda *a, **k: stub)
    monkeypatch.setattr(plots, "sensing_figure", lambda *a, **k: None)
    monkeypatch.setattr("sys.argv", ["evals.sensing"])
    sensing.main()
    assert (tmp_path / "balance" / "sensing.json").is_file()
    # ident.bringup: SIM_DIR is read at import, so a fresh interpreter (no cached module from another test)
    code = "from ident import bringup; print(bringup.SIM_DIR)"
    out = subprocess.run([sys.executable, "-c", code], cwd=paths.ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == str(tmp_path / "bringup" / "sim")


def test_state_dir_env_moves_everything(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert paths.state_dir() == tmp_path
    assert paths.calibration_path() == tmp_path / "calibration.json"
    for n in NAMES:
        assert getattr(paths, n)() == tmp_path / n.removesuffix("_dir"), n
    assert paths.rig_json() == paths.ROOT / "web/assets/rig.json"  # a build product: not moved


def test_state_dir_expands_tilde_and_rejects_relative(monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", "~/sp2-state")
    assert paths.state_dir() == Path.home() / "sp2-state"
    monkeypatch.setenv("SP2_STATE_DIR", "rel/state")
    with pytest.raises(ValueError):
        paths.state_dir()


def test_bind_addr_rejects_local_tailnet(monkeypatch, tmp_path):
    table = json.loads((paths.ROOT / "deploy/endpoints.json").read_text())
    table["services"]["bad"] = {"host": "local", "port": 9999, "bind": "tailnet"}
    f = tmp_path / "e.json"
    f.write_text(json.dumps(table))
    monkeypatch.setenv("SP2_ENDPOINTS", str(f))
    paths.endpoints.cache_clear()
    with pytest.raises(ValueError):
        paths.bind_addr("bad")


def test_calibration_env_beats_state_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    assert paths.calibration_path() == tmp_path / "cal.json"


def test_endpoints_schema():
    t = paths.endpoints()
    assert t["schema"] == "sp2.endpoints/1"
    ports = [s["port"] for s in t["services"].values()]
    assert len(ports) == len(set(ports))
    for name, s in t["services"].items():
        assert s["host"] in (*t["hosts"], "local"), name
        assert s["bind"] in ("loopback", "tailnet"), name
        assert not (s["host"] == "local" and s["bind"] == "tailnet"), name
        assert paths.port(name) == s["port"] and paths.url(name).endswith(f":{s['port']}")
    # the clients the tailnet hubs take, each under its tailnet device name (a service host or not: the user's phone):
    # tailnet addresses only (100.64.0.0/10), never a LAN or public one
    tailnet = ipaddress.ip_network("100.64.0.0/10")
    assert isinstance(t["allow"], dict) and t["allow"], t["allow"]
    assert all(ipaddress.ip_address(ip) in tailnet for ip in t["allow"].values()), t["allow"]


def test_urls_follow_bind():
    assert paths.url("sim") == "http://100.118.39.104:8730"
    assert paths.bind_addr("camd") == "127.0.0.1" and paths.url("dev") == "http://127.0.0.1:8710"
    assert paths.ssh("felix") == "chenliangyu@100.118.39.104"
    with pytest.raises(KeyError):
        paths.port("nope")


def test_cli(capsys):
    assert paths.main(["url", "sim"]) == 0 and capsys.readouterr().out.strip() == "http://100.118.39.104:8730"
    assert paths.main(["port", "nope"]) == 2 and "nope" in capsys.readouterr().err
    assert paths.main(["table"]) == 0 and "camd" in capsys.readouterr().out


def test_paths_imports_stdlib_only():
    code = "import sys, core.paths; sys.exit(1 if {'numpy', 'mujoco', 'coal'} & set(sys.modules) else 0)"
    assert subprocess.run([sys.executable, "-c", code], cwd=paths.ROOT).returncode == 0


def test_server_runs_dir_follows_state_dir(monkeypatch, tmp_path):
    """/runs/ is the state dir's runs/, read when the app is made (not frozen at import)."""
    from host.server import make_app
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    dirs = [dict(r.get_info()).get("directory") for r in make_app().router.resources() if dict(r.get_info()).get("prefix") == "/runs"]
    assert dirs == [tmp_path / "runs"] and (tmp_path / "runs").is_dir()


def test_no_felix_literal_in_code():
    """The hosts' addresses live in deploy/endpoints.json only (tests keep their own fixtures: they pin what they check)."""
    out = subprocess.run(["git", "grep", "-nE", r"100\.118\.39\.104|100\.79\.106\.79", "--", "*.py", "*.sh", "*.mjs", "*.js", "lab",
                          ":!deploy/endpoints.json", ":!tests/"], cwd=paths.ROOT, capture_output=True, text=True)
    assert out.stdout == "", out.stdout
