"""core/paths.py: today's paths by default, one env var moves them, and the endpoint table is well formed."""

import argparse
import importlib
import ipaddress
import json
import subprocess
import sys
from pathlib import Path

import pytest

from host.cal import calib
from core import paths

NAMES = ("tapes_dir", "runs_dir", "board_dir", "logs_dir", "run_dir")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("SP2_STATE_DIR", "SP2_CALIBRATION", "SP2_ENDPOINTS"):
        monkeypatch.delenv(k, raising=False)
    paths.endpoints.cache_clear()
    yield
    paths.endpoints.cache_clear()


def test_defaults_are_todays_paths():
    assert paths.runs_dir() == paths.ROOT / "design/out/runs"
    assert paths.calibration_path() == calib.default_path()
    assert paths.state_dir() == paths.ROOT / "design/out"
    assert paths.rig_json() == paths.ROOT / "web/assets/rig.json"
    assert paths.out_dir("balance") == paths.ROOT / "design/out/balance"


_REAL_PARSE = argparse.ArgumentParser.parse_args  # captured before any test patches it

# (module, argv that makes its parser valid, the attribute holding the -o/--out/--dir default, its state-relative path).
# attr None: the module's --sim directory from bringup._paths (no --dir), which is not an argparse default.
DEFAULTS = [
    ("evals.validate", [], "out", "balance"),
    ("evals.sensing", [], "out", "balance"),
    ("evals.scenarios", [], "out", "balance"),
    ("evals.fidelity", [], "out", "balance"),
    ("evals.montecarlo", [], "out", "balance"),
    ("evals.record", [], "out", "runs"),
    ("ident.validate", ["--selftest"], "out", "validate"),
    ("ident.dryrun", [], "dir", "bringup/dry"),
    ("vision.plate", [], "out", "board"),
    ("ident.bringup", [], None, "bringup/sim"),
]


class _Parsed(Exception):
    """Stops main() right after its parse: no sim, no mkdir, nothing written."""


def _default(monkeypatch, module: str, argv: list, attr):
    mod = importlib.import_module(module)
    if attr is None:
        return mod._paths("sim", None)[1]
    seen = {}

    def grab(self, args=None, namespace=None):
        seen["ns"] = _REAL_PARSE(self, argv, namespace)
        raise _Parsed

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", grab)
    with pytest.raises(_Parsed):
        mod.main()
    return getattr(seen["ns"], attr)


@pytest.mark.parametrize("module,argv,attr,rel", DEFAULTS, ids=[d[0] for d in DEFAULTS])
def test_report_default_follows_state_dir(monkeypatch, module, argv, attr, rel, tmp_path):
    """Each report default lands under SP2_STATE_DIR when it is set, and at the repo's design/out (the old location) when not."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert _default(monkeypatch, module, argv, attr) == tmp_path / rel
    monkeypatch.delenv("SP2_STATE_DIR")
    assert _default(monkeypatch, module, argv, attr) == paths.ROOT / "design/out" / rel


def test_sensing_main_writes_under_state_dir(monkeypatch, tmp_path):
    """The default -o is written, not just computed: sensing's check is stubbed (its seconds are not what this checks)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    sensing, plots = importlib.import_module("evals.sensing"), importlib.import_module("evals.plots")
    zero = [0.0, 0.0]
    stub = {"seen": 1.0, "frame_rms": zero, "est_rms": zero, "vel_rms": zero, "latest_rms": zero, "speed_max": 0.0}
    monkeypatch.setattr(sensing, "check", lambda *a, **k: stub)
    monkeypatch.setattr(plots, "sensing_figure", lambda *a, **k: None)
    monkeypatch.setattr("sys.argv", ["evals.sensing"])
    sensing.main()
    assert (tmp_path / "balance" / "sensing.json").is_file()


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
    table = json.loads((paths.ROOT / "deploy/ops.json").read_text())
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
    assert t["schema"] == "hwc.ops/1"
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
    assert paths.url("camd") == "http://100.118.39.104:8751" and paths.url("dev") == "http://127.0.0.1:8710"
    assert paths.ssh("felix") == "chenliangyu@100.118.39.104"
    with pytest.raises(KeyError):
        paths.port("nope")


def test_only_the_machine_camd_runs_on_uses_it_as_its_own(monkeypatch):
    """#1207: the hub's camera is the camd beside it (its clock); a hub on another machine finds none rather than the real machine's."""
    monkeypatch.setattr(paths, "bind_addr", lambda s: "192.0.2.1")  # (TEST-NET: no machine has it)
    assert paths.own_url("camd") == "http://127.0.0.1:8751"
    monkeypatch.setattr(paths, "bind_addr", lambda s: "127.0.0.1")
    assert paths.own_url("camd") == paths.url("camd")


def test_cli(capsys):
    assert paths.main(["url", "sim"]) == 0 and capsys.readouterr().out.strip() == "http://100.118.39.104:8730"
    assert paths.main(["port", "nope"]) == 2 and "nope" in capsys.readouterr().err
    assert paths.main(["table"]) == 0 and "camd" in capsys.readouterr().out


def test_state_is_the_shell_tools_variable_and_needs_no_table(monkeypatch, tmp_path, capsys):
    """`python -m core.paths state` (space/shard.py, vision/snap.py) answers from SP2_STATE_DIR alone, as deploy/*.sh read it; a stray
    HWC_STATE_DIR (another hwc project's shell) moves nothing; the usage line is this entry's own."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "a"))
    monkeypatch.setenv("HWC_STATE_DIR", str(tmp_path / "zzz"))
    monkeypatch.setenv("SP2_ENDPOINTS", str(tmp_path / "missing.json"))  # no table at all
    paths.endpoints.cache_clear()
    assert paths.state_dir() == tmp_path / "a"
    assert paths.main(["state"]) == 0 and capsys.readouterr().out.strip() == str(tmp_path / "a")
    assert paths.main(["url", "sim"]) == 2 and "missing.json" in capsys.readouterr().err  # the other verbs still need it
    monkeypatch.delenv("SP2_ENDPOINTS")
    paths.endpoints.cache_clear()
    assert paths.main(["bogus"]) == 2 and "python -m core.paths url sim" in capsys.readouterr().err


def test_paths_imports_stdlib_only():
    code = "import sys, core.paths; sys.exit(1 if {'numpy', 'mujoco', 'coal'} & set(sys.modules) else 0)"
    assert subprocess.run([sys.executable, "-c", code], cwd=paths.ROOT).returncode == 0


def test_server_runs_dir_follows_state_dir(monkeypatch, tmp_path):
    """/runs/ is the state dir's runs/, read when the app is made (not frozen at import): a file put there is served."""
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from host.server import make_app

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    app = make_app()
    assert (tmp_path / "runs").is_dir()
    (tmp_path / "runs" / "x.json").write_text('{"run": 1}')

    async def get() -> tuple[int, str]:
        async with TestClient(TestServer(app)) as c:
            r = await c.get("/runs/x.json")
            return r.status, await r.text()

    assert asyncio.run(get()) == (200, '{"run": 1}')


def test_no_felix_literal_in_code():
    """The hosts' addresses live in deploy/ops.json only (tests keep their own fixtures: they pin what they check)."""
    out = subprocess.run(
        ["git", "grep", "-nE", r"100\.118\.39\.104|100\.79\.106\.79", "--", "*.py", "*.sh", "*.mjs", "*.js", "lab", ":!deploy/ops.json", ":!tests/"],
        cwd=paths.ROOT,
        capture_output=True,
        text=True,
    )
    assert out.stdout == "", out.stdout
