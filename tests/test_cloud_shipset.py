"""The tools the box gets (tools/cloud-ship.sh: one tar of scripts) must bring what they source: cloud-state.sh began sourcing
cloud-bill.sh (2026-10-21) and every job on the box printed 'cloud-bill.sh: No such file or directory' until it was shipped too."""

import re
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"


def _shipped() -> set[str]:
    m = re.search(r'tar --no-xattrs -C "\$here" -cf - ([^|]+)\|', (TOOLS / "cloud-ship.sh").read_text())
    assert m, "cloud-ship.sh: the tar of the box's tools"
    return set(m.group(1).split())


def test_every_script_a_shipped_script_sources_is_shipped():
    shipped = _shipped()
    missing = []
    for name in sorted(n for n in shipped if n.endswith(".sh")):
        for dep in re.findall(r'^\s*\.\s+"\$\((?:dirname "\$\{BASH_SOURCE\[0\]\}"|dirname "\$0")\)/([\w.-]+\.sh)"', (TOOLS / name).read_text(), re.M):
            if dep not in shipped:
                missing.append(f"{name} sources {dep}")
    assert not missing, missing


def test_the_box_puts_the_sourced_files_side_by_side():
    text = (TOOLS / "cloud-ship.sh").read_text()
    loop = re.search(r"for f in ([^;]+); do mv -f stage\.\$id/\\\$f tools/\\\$f", text)
    assert loop and {"cloud-state.sh", "cloud-bill.sh"} <= set(loop.group(1).split())  # cloud-state.sh finds cloud-bill.sh next to itself
