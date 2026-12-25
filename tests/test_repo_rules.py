"""Two rules of CLAUDE.md read from the tree: no page runs IK (rule 6: a page would show a pose the host did not certify; the pages draw the
host's joint vectors), and no video of the room is in git (section 5: the repo is public)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tests.helpers import tracked

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("web/*", ".gitignore")

IMPORT = re.compile(r"""(?:\bfrom\s+|\bimport\s*\(?\s*|\bsrc\s*=\s*)['"]([^'"]+)['"]""")
PLATFORM = ROOT / "web/shared/kin/platform.js"


def imported(importer: str, spec: str) -> Path | None:
    """The file a specifier of the importer names (relative, or absolute from web/, which the server serves
    at its root); None for a bare name (three) or a URL."""
    if spec.startswith("/"):
        return (ROOT / "web" / spec.lstrip("/")).resolve()
    if spec.startswith("."):
        return ((ROOT / importer).parent / spec).resolve()
    return None


def test_import_detector_sees_imports() -> None:
    text = "import a from './a.js';\nimport {\n  b,\n} from \"../b.js\"; import './c.js';\nexport * from './d.js';\n"
    text += (
        "const e = await import('./e.js'); <script type=\"module\" src=\"/f.js\"></script>; import * as T from 'three';"
    )
    assert IMPORT.findall(text) == ["./a.js", "../b.js", "./c.js", "./d.js", "./e.js", "/f.js", "three"]
    assert imported("web/control/x.js", "../shared/kin/platform.js") == PLATFORM
    assert imported("web/x.js", "/shared/kin/platform.js") == PLATFORM
    assert imported("web/x.js", "three") is None
    assert imported("web/x.js", "https://cdn.example/three.js") is None


def test_no_page_runs_ik() -> None:
    """The JS IK is gone: its module does not exist and no page names it. Pages draw the host's joint
    vectors (the frame's q, host.targetJoints, POST /api/place); a ghost's plate is placed from the pose."""
    assert not PLATFORM.exists(), "kin/platform.js is back: pages do not run IK (host/rules/place.py answers)"
    users = set()
    for f in tracked(".js", ".mjs", ".html"):
        if f.startswith("web/") and any(
            imported(f, spec) == PLATFORM for spec in IMPORT.findall((ROOT / f).read_text())
        ):
            users.add(f)
    assert not users, f"{sorted(users)} import kin/platform.js: pages do not run IK"


ROOM_FOOTAGE_SUFFIXES = (".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v")


def test_room_footage_is_git_ignored_and_untracked() -> None:
    """CLAUDE.md §5: REAL video never enters git (public repo, #1281). Every video suffix is ignored by .gitignore, so a
    recording written next to the code cannot be staged by `git add -A`; and no tracked file carries one."""
    for suffix in ROOM_FOOTAGE_SUFFIXES:
        probe = f"runs/room-capture{suffix}"
        hit = subprocess.run(["git", "check-ignore", "-q", probe], cwd=ROOT, capture_output=True)
        assert hit.returncode == 0, f"{probe} is not git-ignored: add `*{suffix}` to .gitignore"
    footage = tracked(*ROOM_FOOTAGE_SUFFIXES)
    assert not footage, f"room footage is tracked (git rm --cached it, and keep it outside git): {footage}"
