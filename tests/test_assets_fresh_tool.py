"""tools/assets-fresh.py: fresh, stale (the input that changed, and the command that remakes it) or unknown (no record), by exit code.
The record is source/provenance.py's; the inputs here are temporary files, so the real assets are not touched."""

import json
import subprocess
import sys
from pathlib import Path

from source import provenance

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "assets-fresh.py"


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
