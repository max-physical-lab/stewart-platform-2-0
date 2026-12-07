"""tools/lane-files, the one list of lane files a machine needs to probe its lane from another Mac (tools/run.sh remote_room, tools/where.sh's
probe, tools/labctl_hosts.py LANE_FILES). The list is complete (every file the lane sources is in it, tools/lockf.sh included), the three readers
agree, and a copy made from it runs `lane.sh --room` (#134: the old list left out lane-lib.sh, so the room probe exited 1)."""

import re
import subprocess
import sys
from pathlib import Path

from tests.lane_harness import env as lane_env
from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's lanes are torn down at its end

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
SOURCED = re.compile(r'^\s*\.\s+"\$\(dirname "\$0"\)/([\w.-]+)"', re.M)


def listed() -> list[str]:
    return [line.strip() for line in (TOOLS / "lane-files").read_text().splitlines() if line.strip() and not line.startswith("#")]


def test_the_list_has_every_file_the_lane_sources_and_the_lock_helper():
    names = set(listed())
    sourced = {f for name in ("lane.sh", "lane-mem.sh", "lane-lib.sh") for f in SOURCED.findall((TOOLS / name).read_text())}
    assert sourced <= names and {"lane-lib.sh", "lockf.sh"} <= names, (sorted(sourced), sorted(names))


def test_the_three_readers_share_the_list():
    sys.path.insert(0, str(TOOLS))
    try:
        import labctl_hosts  # pyright: ignore[reportMissingImports]  (tools/ is on sys.path above)
    finally:
        sys.path.pop(0)
    assert labctl_hosts.LANE_FILES == [f"tools/{n}" for n in listed()]
    for reader in ("run.sh", "where.sh"):
        assert "lane-files" in (TOOLS / reader).read_text(), reader


def test_a_copy_of_the_listed_files_runs_the_room_probe(tmp_path):
    """Ship the list as run.sh does (sp2_pack: the names, the ops table and hwc's shell tools, unpacked elsewhere) and run `lane.sh --room`: one `room` line with its twelve fields."""
    dest = tmp_path / "ship"
    dest.mkdir()
    names = " ".join(f"tools/{n}" for n in listed())
    ship = subprocess.run(["sh", "-c", f'. "{TOOLS}/plat.sh" && sp2_pack "{ROOT}" {names}'], capture_output=True, check=True)  # as run.sh ships it
    subprocess.run(["tar", "-C", str(dest), "-xf", "-"], input=ship.stdout, check=True)
    e = {
        k: v
        for k, v in lane_env(tmp_path, slots=8, SP2_PLAT_AVAIL_GB="100", SP2_PLAT_SWAPUSED_MB="0").items()
        if k not in ("HWC_OPS_SH", "UV_PROJECT_ENVIRONMENT")
    }  # only the shipped copy's own tools
    r = subprocess.run(["sh", str(dest / "tools" / "lane.sh"), "--room", "-m", "0.5", "1"], env=e, capture_output=True, text=True, timeout=60)
    fields = r.stdout.split()
    assert (dest / ".hwc-ops" / "ops-lib.sh").exists() and (dest / "deploy" / "ops.json").exists()
    assert r.returncode == 0 and fields[:1] == ["room"] and len(fields) == 12, (r.returncode, r.stdout, r.stderr)
