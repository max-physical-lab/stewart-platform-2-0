"""CLAUDE.md rule 6, the monitor page's half (web/index.html, web/monitor/): it watches the real machine and sends it nothing. The
agent page's own rule (no input at all) and the import closure it shares are in tests/test_repo_rules.py."""

import re

from tests.test_repo_rules import IMPORT, ROOT, agent_page_closure, hwc_web, input_taking_page, resolve_import

SENDS = re.compile(r"\.send\(|\bfetch\(|\bXMLHttpRequest\b|\bsendBeacon\b|\bEventSource\b")
SOCKET = re.compile(r"new WebSocket\(([^;]*)\);")
SHARED_3D = ROOT / "web/shared/boot.js"  # the 3D stack, every page's (tests/test_repo_rules.py: shared modules take no input)


def test_monitor_page_sends_nothing() -> None:
    """The monitor page (web/index.html, web/monitor/): read-only toward the machine. Its only input is its own on/off toggle; it opens
    one socket, /ws/monitor (host/tools/monitorfeed.py drops what a page sends there and sends nothing upstream), sends on none, fetches
    nothing, and loads no other page's module (web/control's commands, web/replay; hwc's operator/, replay/)."""
    assert SENDS.search("ws.send(x)") and SENDS.search("await fetch('/api')") and not SENDS.search("sendStatus(); fetched")
    hwc = hwc_web()
    closure = agent_page_closure(hwc, "web/index.html")
    mine = {f for f in closure if f.is_relative_to(ROOT / "web/monitor") or f == ROOT / "web/index.html"}
    # and what its own modules import besides the 3D stack (web/shared/crank.js…): those run on its data too
    direct = {t for f in mine for spec in IMPORT.findall(f.read_text()) if (t := resolve_import(f, spec, hwc)) is not None}
    own = sorted(mine | {f for f in direct if f.is_relative_to(ROOT / "web") and f != SHARED_3D})
    assert ROOT / "web/shared/crank.js" in own
    assert {ROOT / "web/monitor/main.js", ROOT / "web/monitor/view.js", ROOT / "web/monitor/render.js"} <= set(own)
    reached = {str(f): page for f in sorted(closure) if (page := input_taking_page(f, hwc))}
    assert not reached, f"the monitor page loads another page's modules: {reached}"
    sends = {str(f.relative_to(ROOT)): SENDS.findall(f.read_text()) for f in own if SENDS.search(f.read_text())}
    assert not sends, f"the monitor page sends (it only watches: /ws/monitor, one way): {sends}"
    sockets = [m for f in own for m in SOCKET.findall(f.read_text())]
    assert sockets and all(m.strip() == "`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/monitor`" for m in sockets), (
        f"the monitor page's sockets: {sockets} (only /ws/monitor)"
    )
