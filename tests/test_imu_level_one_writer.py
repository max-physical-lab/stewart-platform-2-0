"""`imu.level_rad` (the base's level: the true vertical in the encoders' frame) has ONE writer module, host/cal/imucal.py (#899): the IMU path
(`imurec level|calibrate` → `calrun.adopt`, host/calrun/caladopt.py; offline host/analysis/imuana.py). The ball-stop level steps that were a second
producer of the same numbers are gone; a new module that sets the key (a subscript store, a dict literal key, a `level_rad=` argument) fails here."""

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELECTED_BY = ("*.py",)
OWNER = "host/cal/imucal.py"
KEY = "level_rad"


def _sets_key(tree: ast.AST) -> bool:
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Subscript)
            and isinstance(n.ctx, ast.Store)
            and isinstance(n.slice, ast.Constant)
            and n.slice.value == KEY
        ):
            return True
        if isinstance(n, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == KEY for k in n.keys):
            return True
        if isinstance(n, ast.keyword) and n.arg == KEY:
            return True
    return False


def test_only_imucal_writes_the_base_level():
    files = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    writers = sorted(
        f
        for f in files
        if not f.startswith(("tests/", "bench/")) and _sets_key(ast.parse((ROOT / f).read_text(encoding="utf-8")))
    )
    assert writers == [OWNER], writers
