"""The interactive pages draw the display model (web/shared/boot.js DISPLAY_MODEL: display GLB, baked by twin/display.py at the bound of
twin/displayterms.py; #474, #488): control, monitor and replay pass `display: true` to boot (replay through startReplay's boot options);
the agent page passes none, so its captures are the model as built. One name for the file, in one place; no page simplifies at load."""

import re

from tests.test_repo_rules import ROOT

DEFINED = re.compile(r"const DISPLAY_MODEL = 'model_display\.glb';")
PASSED = re.compile(r"\bdisplay: true\b")
SIMPLIFY_OPTION = re.compile(r"\bsimplify\b|\bSIMPLIFY\b")
INTERACTIVE = ("web/control/start.js", "web/monitor/main.js", "web/replay/main.js")


def test_the_display_model_is_named_once() -> None:
    """The file's name is defined once, in web/shared/boot.js: no page keeps its own copy of it."""
    named = [
        p.relative_to(ROOT).as_posix()
        for p in sorted((ROOT / "web").rglob("*.js"))
        if "assets" not in p.parts and "model_display" in p.read_text()
    ]
    assert named == ["web/shared/boot.js"], named
    assert DEFINED.search((ROOT / "web/shared/boot.js").read_text())


def test_interactive_pages_draw_the_display_model() -> None:
    """control, monitor and replay pass display: true to boot."""
    for rel in INTERACTIVE:
        assert PASSED.search((ROOT / rel).read_text()), f"{rel} does not draw the display model"


def test_no_page_simplifies_the_model_at_load() -> None:
    """The bound is baked (twin/display.py): no page passes a simplify option or imports the bound."""
    for rel in INTERACTIVE + ("web/shared/boot.js",):
        assert not SIMPLIFY_OPTION.search((ROOT / rel).read_text()), f"{rel} still simplifies at load"


def test_agent_page_draws_as_built() -> None:
    """The agent page's startAgent passes no display option: its captures are the model as built."""
    assert not PASSED.search((ROOT / "web/main.js").read_text())
