"""CLAUDE.md rule 6, the monitor page's half (web/index.html, web/monitor/): it watches the real machine and sends it nothing. The
agent page's own rule (no input at all) and the import closure it shares are in tests/test_repo_rules.py."""

import re
from pathlib import Path

from tests.test_repo_rules import IMPORT, ROOT, agent_page_closure, hwc_web, input_taking_page, resolve_import

SENDS = re.compile(r"\.send\(|\bfetch\(|\bXMLHttpRequest\b|\bsendBeacon\b|\bEventSource\b")
SOCKET = re.compile(r"new WebSocket\(([^;]*)\);")
URL = "`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/monitor`"  # the one socket, as web/monitor/main.js opens it
SHARED_3D = (
    ROOT / "web/shared/boot.js"
)  # the 3D stack, every page's (tests/test_repo_rules.py: shared modules take no input)


def page_modules(hwc: Path) -> list[Path]:
    """The monitor page's own files (web/index.html, web/monitor/) and what they import from web/ besides the 3D stack (web/shared/crank.js…)."""
    closure = agent_page_closure(hwc, "web/index.html")
    mine = {f for f in closure if f.is_relative_to(ROOT / "web/monitor") or f == ROOT / "web/index.html"}
    direct = {
        t for f in mine for spec in IMPORT.findall(f.read_text()) if (t := resolve_import(f, spec, hwc)) is not None
    }
    return sorted(mine | {f for f in direct if f.is_relative_to(ROOT / "web") and f != SHARED_3D})


def test_monitor_page_sends_nothing() -> None:
    """The monitor page (web/index.html, web/monitor/): read-only toward the machine. Its only input is its own on/off toggle; it opens
    one socket, /ws/monitor (host/tools/monitorfeed.py drops what a page sends there and sends nothing upstream), sends on none, fetches
    nothing, and loads no other page's module (web/control's commands, web/replay; hwc's operator/, replay/). Its scan stops at the 3D stack
    (web/shared/boot.js and what it loads, every page's): that asks only the hub serving the page (rig, /api/inspect's queries), never
    the real one; the one way to the real hub is the relay, which sends it nothing (tests/test_monitorfeed.py)."""
    assert (
        SENDS.search("ws.send(x)") and SENDS.search("await fetch('/api')") and not SENDS.search("sendStatus(); fetched")
    )
    hwc = hwc_web()
    own = page_modules(hwc)
    assert {
        ROOT / "web/monitor/main.js",
        ROOT / "web/monitor/view.js",
        ROOT / "web/monitor/render.js",
        ROOT / "web/shared/crank.js",
    } <= set(own)
    reached = {str(f): page for f in agent_page_closure(hwc, "web/index.html") if (page := input_taking_page(f, hwc))}
    assert not reached, f"the monitor page loads another page's modules: {reached}"
    sends = {str(f.relative_to(ROOT)): SENDS.findall(f.read_text()) for f in own if SENDS.search(f.read_text())}
    assert not sends, f"the monitor page sends (it only watches: /ws/monitor, one way): {sends}"
    sockets = [m.strip() for f in own for m in SOCKET.findall(f.read_text())]
    assert sockets and set(sockets) == {URL}, f"the monitor page's sockets: {sockets} (only this host's /ws/monitor)"


def test_monitor_page_asks_for_no_frame_while_idle() -> None:
    """web/monitor/main.js: the one animation-frame request is wake()'s, and wake() is reached only from a change (changed(), the held
    frame's slow timer, the boot). Off, or on with no frame, the page runs no loop: it was 60 callbacks a second idle (issue #474)."""
    src = (ROOT / "web/monitor/main.js").read_text()
    assert src.count(
        "requestAnimationFrame(tick)"
    ) == 1 and "const wake = () => { raf ||= requestAnimationFrame(tick); };" in " ".join(src.split())
    assert "requestAnimationFrame(" not in src.replace("requestAnimationFrame(tick)", "")
