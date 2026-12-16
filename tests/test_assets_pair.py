"""host/tools/assetspair.py (the pair check, run after the leaf judge source/assetsfresh.py): rig JSON and stewart XML must close together at the
zero pose, and the command felix-run asks names a mixed pair with its fix. The record checks are source/provenance.py's (test_assets_fresh.py).
Temporary pairs are copies of the real build's files, so the real assets are not touched."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from core import paths
from host.tools import assetspair
from source import assetsfresh, provenance
from tests.built import _built

ROOT = Path(__file__).resolve().parent.parent


def pair_into(tmp: Path) -> Path:
    """An assets dir holding a copy of the built rig JSON, stewart XML and the drive fit the model loads beside it (#215; a missing one fails
    the test: `npm run build`, never skips)."""
    assets = tmp / "assets"
    assets.mkdir()
    for name in ("rig.json", "stewart.xml", "servo.json"):
        (assets / name).write_bytes(_built(name).read_bytes())
    return assets


def test_a_matched_pair_closes_at_home(tmp_path):
    assert assetspair.pair_fault(pair_into(tmp_path)) is None


def test_a_mixed_pair_names_the_gap_and_the_command(tmp_path):
    assets = pair_into(tmp_path)
    xml = assets / "stewart.xml"
    s = xml.read_text()
    m = re.search(
        r'<site name="tip0" pos="([^"]+)"', s
    )  # tip0 moved 5 mm along x: this leg's rod no longer meets its socket
    assert m is not None
    x = [float(v) for v in m.group(1).split()]
    x[0] += 0.005
    xml.write_text(s.replace(m.group(0), f'<site name="tip0" pos="{x[0]:.10f} {x[1]:.10f} {x[2]:.10f}"', 1))
    fault = assetspair.pair_fault(assets)
    assert fault is not None and "mixed pair" in fault and "npm run build" in fault


def test_a_pair_that_does_not_load_is_a_fault_not_a_crash(tmp_path):
    assets = pair_into(tmp_path)
    (assets / "stewart.xml").write_text("<mujoco")
    fault = assetspair.pair_fault(assets)
    assert fault is not None and "do not load as one model" in fault


def test_the_pair_is_judged_only_when_both_members_are_here(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "ASSETS", tmp_path)
    monkeypatch.setattr(assetsfresh, "refusals", lambda: [])
    monkeypatch.setattr(assetspair, "pair_fault", lambda d: "judged")
    assert assetspair.refusals() == []  # nothing here: no pair to judge
    (tmp_path / "rig.json").write_bytes(_built("rig.json").read_bytes())
    assert assetspair.refusals() == []  # one member only


def test_the_pair_command_refuses_a_mixed_pair_and_names_it(tmp_path, monkeypatch, capsys):
    assets = pair_into(tmp_path)
    monkeypatch.setattr(paths, "ASSETS", assets)
    monkeypatch.setattr(
        assetsfresh, "stale", lambda xml=None: None
    )  # the provenance and motion-space checks are not this test's
    monkeypatch.setattr(provenance, "report", lambda assets=None: {})
    monkeypatch.setattr(provenance, "stale_lines", lambda report: [])
    monkeypatch.setattr(assetspair, "pair_fault", lambda d: "rig.json and stewart.xml are a mixed pair: fixture")
    assert assetspair.main([]) == 1
    err = capsys.readouterr().err
    assert "check: pair" in err and "mixed pair: fixture" in err


def test_the_leaf_judge_does_not_load_the_pair(monkeypatch):
    """The leaf judge's refusals() never import host/tools/assetspair.py (MuJoCo is behind it)."""
    monkeypatch.setattr(assetsfresh, "stale", lambda xml=None: None)
    monkeypatch.setattr(provenance, "stale_lines", lambda report: [])
    monkeypatch.setattr(provenance, "report", lambda assets=None: {})
    sys.modules.pop("host.tools.assetspair", None)
    assert assetsfresh.refusals() == []
    assert "host.tools.assetspair" not in sys.modules


def test_the_judge_stays_a_leaf_in_a_fresh_process():
    """source/assetsfresh.py imports no simulator and not the pair module (host/tools/assetspair.py is its own command)."""
    code = "import sys\nfrom source import assetsfresh\nprint(int('mujoco' in sys.modules), int('host.tools.assetspair' in sys.modules), int('coal' in sys.modules))"
    out = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n{code}"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout.split()
    assert out == ["0", "0", "0"]


@pytest.mark.parametrize(("refusals", "code"), [([], 0), (["stale assets (check: x): y"], 1)])
def test_exit_contract_fresh_or_stale(monkeypatch, refusals, code, capsys):
    monkeypatch.setattr(assetsfresh, "refusals", lambda: refusals)
    assert assetsfresh.main([]) == code


def test_exit_2_is_a_crash_not_a_stale_product(monkeypatch, capsys):
    monkeypatch.setattr(assetsfresh, "refusals", lambda pair=False: (_ for _ in ()).throw(ValueError("boom")))
    assert assetsfresh.main([]) == 2
    assert "ValueError: boom" in capsys.readouterr().err


def test_cli_repairable_passes_what_a_repair_remedies_and_never_a_mixed_pair(monkeypatch, tmp_path):
    """#915: the pull's second check runs the whole judge, so `--repairable` must pass a stale delivery table here too; a mixed pair has no repair."""
    delivery = "delivery.json      stale: term firmware"
    mixed = "stale assets (check: pair, host/tools/assetspair.py): a mixed pair"
    for lines, rc in (([delivery], 0), ([mixed], 1), ([delivery, mixed], 1)):
        monkeypatch.setattr(assetspair, "refusals", lambda assets, lines=lines: list(lines))
        assert assetspair.main(["--repairable", str(tmp_path)]) == rc, lines
