"""tools/plat.sh: the machine facts, the same function names on Darwin and Linux."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def plat(script: str) -> str:
    return subprocess.run(["sh", "-c", f'. "{ROOT}/tools/plat.sh"; {script}'], capture_output=True, text=True, check=True).stdout.strip()


def sysctl(name: str) -> int:
    return int(subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, check=True).stdout)


def test_the_facts_agree_with_python():
    assert int(plat("plat_ncpu")) == os.cpu_count()
    assert int(plat("plat_memgb")) >= 1 and int(plat("plat_membytes")) >= 2**30
    load = os.getloadavg()[0]
    assert abs(float(plat("plat_loadavg")) - load) <= 0.5 + 0.1 * load  # the 1-minute average barely moves between the reads
    assert plat("plat_os") in ("darwin", "linux")


def test_the_core_counts_are_the_platforms_own():
    ncpu, perf, phys = (int(plat(f)) for f in ("plat_ncpu", "plat_pcores", "plat_pcores_physical"))
    assert 1 <= phys <= perf <= ncpu
    if plat("plat_os") == "darwin":
        assert perf == sysctl("hw.perflevel0.logicalcpu") and phys == sysctl("hw.perflevel0.physicalcpu")
    else:
        pairs = {(p.parent.joinpath("topology/physical_package_id").read_text(), p.parent.joinpath("topology/core_id").read_text())
                 for p in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/topology/core_id")}
        assert phys == (len(pairs) or ncpu)  # the distinct cores, or nproc --all where /sys has no topology


def test_mtime_is_the_files_not_a_filesystem_report(tmp_path):
    """BSD `stat -f %m` is the mtime; on Linux the same words print a filesystem report (a ledger test failed on it)."""
    f = tmp_path / "f"
    f.write_text("x")
    os.utime(f, (1_700_000_000, 1_700_000_000))
    assert plat(f'plat_mtime "{f}"') == "1700000000" and plat(f'plat_mtime "{tmp_path}/none"') == "0"


def test_available_memory_is_the_platforms_own_and_overridable(tmp_path):
    """plat_availgb: macOS free + inactive + speculative + purgeable pages, Linux MemAvailable (GB); the test overrides win, the file re-read at each call."""
    total = int(plat("plat_membytes")) / 2**30
    assert 0 < float(plat("plat_availgb")) <= total
    assert plat('SP2_PLAT_AVAIL_GB=7.5 plat_availgb') == "7.5"
    f = tmp_path / "avail"
    f.write_text("3.0\n")
    assert plat(f'SP2_PLAT_AVAIL_FILE="{f}" SP2_PLAT_AVAIL_GB=9 plat_availgb') == "3.0"


def test_paging_is_a_yes_or_no_and_overridable(tmp_path):
    """plat_swapping: 0 or 1 from the kernel (macOS pressure level or swapouts in 1 s; Linux PSI or pswpout); the test overrides win."""
    assert plat("plat_swapping") in ("0", "1")
    assert plat("SP2_PLAT_SWAPPING=1 plat_swapping") == "1"
    f = tmp_path / "s"
    f.write_text("0\n")
    assert plat(f'SP2_PLAT_SWAPPING_FILE="{f}" SP2_PLAT_SWAPPING=1 plat_swapping') == "0"
