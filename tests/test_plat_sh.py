"""tools/plat.sh: the machine facts, the same function names on Darwin and Linux."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def plat(script: str) -> str:
    return subprocess.run(["sh", "-c", f'. "{ROOT}/tools/plat.sh"; {script}'], capture_output=True, text=True, check=True).stdout.strip()


def test_the_facts_agree_with_python():
    assert int(plat("plat_ncpu")) == os.cpu_count()
    assert 1 <= int(plat("plat_pcores")) <= int(plat("plat_ncpu"))
    assert int(plat("plat_memgb")) >= 1 and int(plat("plat_membytes")) >= 2**30
    assert abs(float(plat("plat_loadavg")) - os.getloadavg()[0]) < max(5, int(plat("plat_ncpu")))  # the load moves between the reads
    assert plat("plat_os") in ("darwin", "linux")


def test_mtime_is_the_files_not_a_filesystem_report(tmp_path):
    """BSD `stat -f %m` is the mtime; on Linux the same words print a filesystem report (a ledger test failed on it)."""
    f = tmp_path / "f"
    f.write_text("x")
    os.utime(f, (1_700_000_000, 1_700_000_000))
    assert plat(f'plat_mtime "{f}"') == "1700000000" and plat(f'plat_mtime "{tmp_path}/none"') == "0"
