"""tools/assets-fresh.py: fresh, stale (the input that changed, and the command that remakes it) or unknown (no record), by exit code.
The record is source/provenance.py's; the inputs here are temporary files, so the real assets are not touched."""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

from source import provenance
from tests.built import _built

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "assets-fresh.py"


def tool():
    spec = importlib.util.spec_from_file_location("assets_fresh", TOOL)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(assets: Path) -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(TOOL), str(assets)], capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


def build(tmp: Path) -> tuple[Path, Path]:
    """An assets dir whose build record names one input file (the STEP it was built from)."""
    assets = tmp / "assets"
    assets.mkdir()
    step = tmp / "cad.step"
    step.write_text("STEP v1")
    provenance.record("build", "twin.build", "npm run build", ["twin/build.py"], [step], path=assets / "provenance.json")
    return assets, step


def test_a_missing_directory_is_unknown(tmp_path):
    code, line = run(tmp_path / "nowhere")
    assert code == 2 and line.startswith("unknown") and "npm run assets" in line


def test_no_build_record_is_unknown(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    code, line = run(assets)
    assert code == 2 and "no build record" in line and "npm run assets" in line


def test_built_from_the_same_inputs_is_fresh(tmp_path):
    assets, _ = build(tmp_path)
    code, line = run(assets)
    assert code == 0 and line.startswith("fresh: built at")


def test_a_changed_input_is_stale_and_names_it_and_the_command(tmp_path):
    assets, step = build(tmp_path)
    step.write_text("STEP v2")  # e.g. a crank of another length, from another checkout
    code, line = run(assets)
    assert code == 1 and line.startswith("stale: build (") and str(step.resolve()) in line and "run `npm run build`" in line


def test_a_record_with_a_missing_input_is_stale(tmp_path):
    assets, step = build(tmp_path)
    step.unlink()
    code, line = run(assets)
    assert code == 1 and "stale" in line


def test_the_record_is_read_as_written(tmp_path):
    assets, _ = build(tmp_path)
    doc = json.loads((assets / "provenance.json").read_text())
    assert set(doc) == {"build"} and doc["build"]["producer"] == "twin.build"


def pair_into(tmp: Path, src: Path) -> Path:
    """An assets dir with a build record and rig.json + stewart.xml copied from `src` (a real build's pair)."""
    assets, _ = build(tmp)
    for name in ("rig.json", "stewart.xml"):
        (assets / name).write_bytes((src / name).read_bytes())
    return assets


def real_assets() -> Path:
    """The built pair's directory: a missing rig.json or stewart.xml fails the test (`npm run build`), never skips it."""
    _built("stewart.xml")
    return _built("rig.json").parent


def test_a_record_without_the_pair_is_judged_by_the_record_alone(tmp_path):
    """The tool checks the pair only when both rig.json and stewart.xml are here: without them the record decides."""
    assets, _ = build(tmp_path)
    assert not (assets / "rig.json").exists() and not (assets / "stewart.xml").exists()
    code, line = run(assets)
    assert code == 0 and line.startswith("fresh: built at") and "pair" not in line


def test_a_matched_pair_closes_at_home_and_is_fresh(tmp_path):
    assets = pair_into(tmp_path, real_assets())
    assert tool().pair_fault(assets) is None
    code, line = run(assets)
    assert code == 0 and line.startswith("fresh: built at")


def test_a_mixed_pair_is_stale_even_with_a_fresh_record(tmp_path):
    assets = pair_into(tmp_path, real_assets())
    xml = assets / "stewart.xml"
    s = xml.read_text()
    m = re.search(r'<site name="tip0" pos="([^"]+)"', s)  # tip0 moved 5 mm along x: this leg's rod no longer meets its socket
    assert m is not None
    x = [float(v) for v in m.group(1).split()]
    x[0] += 0.005
    xml.write_text(s.replace(m.group(0), f'<site name="tip0" pos="{x[0]:.10f} {x[1]:.10f} {x[2]:.10f}"', 1))
    code, line = run(assets)
    assert code == 1 and line.startswith("stale: pair (") and "mixed pair" in line and "npm run build" in line
