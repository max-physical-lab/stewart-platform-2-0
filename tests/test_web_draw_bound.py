"""The interactive pages draw the model at one shared bound (web/shared/boot.js SIMPLIFY, the hwc simplifier's relative error): control,
monitor and replay pass it to boot; the agent page passes none, so its captures stay exact. One definition, no copy per page (issue #474)."""

import re

from tests.test_repo_rules import ROOT

DEFINED = re.compile(r"export const SIMPLIFY = [\d.]+;")
IMPORTED = re.compile(r"import \{[^}]*\bSIMPLIFY\b[^}]*\} from '(?:\.\./shared|\./shared)/boot\.js';")
PASSED = re.compile(r"\bsimplify: SIMPLIFY\b")
INTERACTIVE = ("web/control/start.js", "web/monitor/main.js", "web/replay/main.js")


def test_one_definition_of_the_draw_bound() -> None:
    """The bound is defined once, in web/shared/boot.js: no page keeps its own copy of the number."""
    defined = [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "web").rglob("*.js")) if "assets" not in p.parts and DEFINED.search(p.read_text())]
    assert defined == ["web/shared/boot.js"], defined


def test_interactive_pages_draw_at_the_shared_bound() -> None:
    """control, monitor and replay import the shared SIMPLIFY and pass it to boot (replay through startReplay's boot options)."""
    for rel in INTERACTIVE:
        src = (ROOT / rel).read_text()
        assert IMPORTED.search(src) and PASSED.search(src), f"{rel} does not draw at the shared bound"


def test_agent_page_draws_as_built() -> None:
    """The agent page's startAgent passes no simplify option: its captures are the model as built."""
    assert not PASSED.search((ROOT / "web/main.js").read_text())
