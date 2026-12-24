"""The three library the pages load is the vendored copy web/vendor/three: pinned, hashed, and no page loads a script from a CDN.

The control page holds /ws control of the machine; a CDN script with no integrity check runs whatever the CDN serves. The
dependency audit (deps.yml, `npm audit`) sees three only because it is a runtime dependency, and the bytes that ship are the
ones git holds here (tools/vendor-three.sh writes them and SHA256SUMS).
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("web/*.js", "web/vendor/three/*")
VENDOR = ROOT / "web" / "vendor" / "three"
# not vendored bytes: the sums file itself, and macOS's Spotlight opt-out marker a machine drops into build/ dirs (.git/info/exclude, never shipped)
LOCAL = frozenset({"SHA256SUMS", ".metadata_never_index"})
PAGES = ("agent.html", "control.html", "replay.html")
# import/export statements start a line (`import {` … `} from 'a'`, `import 'a'`, `export * from 'a'`); dynamic `import('a')`.
# Anchored to the line start so a URL in a comment ("loaded from 'https://…'") is not an import.
SPECIFIER = re.compile(
    r"""^\s*(?:import|export)\b[^;'"]*?\bfrom\s*['"]([^'"]+)['"]|^\s*import\s*['"]([^'"]+)['"]|\bimport\(\s*['"]([^'"]+)['"]""",
    re.M,
)
IMPORTMAP = re.compile(r'<script type="importmap">\s*(\{.*?\})\s*</script>', re.S)


def recorded() -> dict[str, str]:
    out = {}
    for line in (VENDOR / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        out[name] = digest
    return out


def specifiers(path: Path) -> list[str]:
    return [spec for hit in SPECIFIER.findall(path.read_text(encoding="utf-8")) for spec in hit if spec]


def test_sums_cover_exactly_the_vendored_files_and_match_their_bytes():
    sums = recorded()
    on_disk = {p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*") if p.is_file() and p.name not in LOCAL}
    assert set(sums) == on_disk
    for name, digest in sums.items():
        assert hashlib.sha256((VENDOR / name).read_bytes()).hexdigest() == digest, name


def test_package_pin_is_the_vendored_revision():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert "three" not in pkg.get("devDependencies", {}), "three is shipped: it must be a runtime dependency"
    revision = re.search(r"const REVISION = '(\d+)'", (VENDOR / "build" / "three.core.js").read_text(encoding="utf-8"))
    assert revision is not None
    assert pkg["dependencies"]["three"] == f"0.{revision.group(1)}.0"


@pytest.mark.parametrize("page", PAGES)
def test_page_loads_three_from_the_repo_not_a_cdn(page: str):
    html = (ROOT / "web" / page).read_text(encoding="utf-8")
    assert not re.search(r"https?://", html), f"{page} loads a URL: the page's scripts must be served by this server"
    found = IMPORTMAP.search(html)
    assert found is not None, f"{page} has no importmap"
    imports = json.loads(found.group(1))["imports"]
    assert imports["three"] == "/vendor/three/build/three.module.js"
    assert imports["three/addons/"] == "/vendor/three/examples/jsm/"


def test_vendored_modules_import_only_vendored_files():
    sums = recorded()
    for name in sums:
        if not name.endswith(".js"):
            continue
        for spec in specifiers(VENDOR / name):
            if spec == "three":
                continue
            assert spec.startswith("."), f"{name} imports {spec}: nothing outside the vendored copy"
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), spec))
            assert target in sums, f"{name} imports {spec}, which tools/vendor-three.sh does not copy"


def test_every_three_addon_the_pages_and_hwc_import_is_vendored():
    sums = recorded()
    roots = [ROOT / "web"]
    hwc = ROOT / ".hwc-web"  # hw-console's browser modules: lint.sh links them here (gitignored)
    if hwc.is_dir():
        roots.append(hwc)
    for base in roots:
        for path in base.rglob("*.js"):
            if VENDOR in path.parents or "assets" in path.parts:
                continue
            for spec in specifiers(path):
                if spec.startswith("three/addons/"):
                    rel = "examples/jsm/" + spec[len("three/addons/") :]
                    assert rel in sums, (
                        f"{path.relative_to(ROOT)} imports {spec}: add {rel} to tools/vendor-three.sh and re-vendor"
                    )
