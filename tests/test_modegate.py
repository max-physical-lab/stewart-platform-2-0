"""host/modegate.py: the readiness document (08 §4.3) and its one table of codes."""

import re
from pathlib import Path
from types import SimpleNamespace

from host import modegate
from host.modereg import MODES

ROOT = Path(__file__).resolve().parents[1]


def _live(kind=None, rig="platform"):
    return SimpleNamespace(spec=SimpleNamespace(kind=kind) if kind else None, rig_kind=rig)


def test_every_code_is_in_the_table():
    """CODES is 08 §4.3's table (its code column), and every code a document carries is one of them."""
    doc = next(p for p in (ROOT / "docs" / "unify-plan").glob("08-*.md")).read_text()
    table = doc[doc.index("**`missing[].code` 一覽"):]
    table = table[:table.index("\n\n", table.index("| code |"))]
    codes = {c for row in table.splitlines()[2:] for c in re.findall(r"`([a-z_]+)(?::<id>)?`", row.split("|")[1])}
    assert set(modegate.CODES) == codes - {"rig_mismatch", "rig_unstamped"}, codes ^ set(modegate.CODES)
    assert all(c in modegate.CODES for m in MODES.values() for c in m.needs)
    for kind, rig in (("sim", "platform"), ("emu", "platform"), ("real", "platform"), ("real", "crank-level")):
        for m in modegate.report(_live(kind, rig))["modes"].values():
            assert all(x["code"] in modegate.CODES and x["why"] for x in m["missing"])


def test_every_hint_parses():
    from host.client import cli

    ap = cli.parser()
    for hint in modegate.HINTS.values():
        argv = hint.split()
        assert argv[:5] == ["uv", "run", "python", "-m", "host.client"], hint
        ap.parse_args(argv[5:])


def test_p1_rules():
    ok = lambda doc: {n for n, m in doc["modes"].items() if m["ok"]}  # noqa: E731
    sim = modegate.report(_live())
    assert sim["kind"] == "sim" and ok(sim) == set(MODES)
    real = modegate.report(_live("real"))
    assert ok(real) == {"idle", "move", "script"}
    assert [x["code"] for x in real["modes"]["balance"]["missing"]] == ["stage_max", "camera", "ball", "tilt_cap"]
    assert ok(modegate.report(_live("emu", "crank-level"))) == {"idle"}
    assert modegate.report(_live("emu", "crank-level"))["modes"]["move"]["missing"][0]["code"] == "rig"
    assert set(real["modes"]["catch"]) == {"ok", "stage", "tier", "scale", "tiltCapDeg", "missing"}
    assert modegate.refusal(real, "idle") is None and "stage_max" in (modegate.refusal(real, "rally") or "")
