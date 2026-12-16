"""tools/plat.sh: the machine facts, the same function names on Darwin and Linux."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def plat(script: str) -> str:
    return subprocess.run(
        ["sh", "-c", f'. "{ROOT}/tools/plat.sh"; {script}'], capture_output=True, text=True, check=True
    ).stdout.strip()


def sysctl(name: str) -> int:
    return int(subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, check=True).stdout)


def test_the_facts_agree_with_python():
    assert int(plat("plat_ncpu")) == os.cpu_count()
    assert int(plat("plat_memgb")) >= 1 and int(plat("plat_membytes")) >= 2**30
    load = os.getloadavg()[0]
    assert (
        abs(float(plat("plat_loadavg")) - load) <= 0.5 + 0.1 * load
    )  # the 1-minute average barely moves between the reads
    assert plat("plat_os") in ("darwin", "linux")


def test_the_core_counts_are_the_platforms_own():
    ncpu, perf, phys = (int(plat(f)) for f in ("plat_ncpu", "plat_pcores", "plat_pcores_physical"))
    assert 1 <= phys <= perf <= ncpu
    if plat("plat_os") == "darwin":
        assert perf == sysctl("hw.perflevel0.logicalcpu") and phys == sysctl("hw.perflevel0.physicalcpu")
    else:
        pairs = {
            (p.parent.joinpath("physical_package_id").read_text(), p.parent.joinpath("core_id").read_text())
            for p in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/topology/core_id")
        }
        assert phys == (len(pairs) or ncpu)  # the distinct cores, or nproc --all where /sys has no topology


def test_mtime_is_the_files_not_a_filesystem_report(tmp_path):
    """BSD `stat -f %m` is the mtime; on Linux the same words print a filesystem report (a ledger test failed on it)."""
    f = tmp_path / "f"
    f.write_text("x")
    os.utime(f, (1_700_000_000, 1_700_000_000))
    assert plat(f'plat_mtime "{f}"') == "1700000000" and plat(f'plat_mtime "{tmp_path}/none"') == "0"


def test_plat_machine_names_the_host_of_the_ops_table_this_mac_has_an_ip_of(tmp_path):
    """plat_machine is the table's host whose ip this machine has (deploy/ops.json: the one place the Macs' addresses live; the other Mac gets
    the table shipped beside the lane files), `unknown` with no table, and the override wins."""
    hosts = {"box": {"ip": "127.0.0.1", "ssh": "me@127.0.0.1"}, "elsewhere": {"ip": "100.64.9.9", "ssh": "x"}}
    table = tmp_path / "ops.json"
    table.write_text(
        json.dumps(
            {
                "schema": "hwc.ops/1",
                "project": "p",
                "slug": "p",
                "hosts": hosts,
                "services": {"dev": {"host": "local", "port": 8710, "bind": "loopback"}},
            }
        )
    )
    run = lambda env, cmd="plat_machine": subprocess.run(
        ["sh", "-c", f'. "{ROOT}/tools/plat.sh"; {cmd}'],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert run({"HWC_OPS_FILE": str(table)}) == "box"  # (every Mac has 127.0.0.1)
    assert run({"HWC_OPS_FILE": str(table), "SP2_PLAT_MACHINE": "felix"}) == "felix"
    real = json.loads((ROOT / "deploy" / "ops.json").read_text())["hosts"]
    assert {"oscar", "felix"} <= set(real) and all(
        h["ip"].startswith("100.") for h in real.values()
    )  # the real table names both Macs by tailnet ip


def test_available_memory_is_the_platforms_own_and_overridable(tmp_path):
    """plat_availgb: macOS free + inactive + speculative + purgeable pages, Linux MemAvailable (GB); the test overrides win, the file re-read at each call."""
    total = int(plat("plat_membytes")) / 2**30
    assert 0 < float(plat("plat_availgb")) <= total
    assert plat("SP2_PLAT_AVAIL_GB=7.5 plat_availgb") == "7.5"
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


def test_swap_used_is_mb_and_overridable(tmp_path):
    """plat_swapused: MB in use (macOS vm.swapusage, Linux SwapTotal − SwapFree); the test overrides win, the file re-read at each call."""
    assert float(plat("plat_swapused")) >= 0
    assert plat("SP2_PLAT_SWAPUSED_MB=700 plat_swapused") == "700"
    f = tmp_path / "u"
    f.write_text("1500\n")
    assert plat(f'SP2_PLAT_SWAPUSED_FILE="{f}" SP2_PLAT_SWAPUSED_MB=9 plat_swapused') == "1500"


def test_the_process_tree_is_the_descendants_parents_first_and_its_rss_a_sum(tmp_path):
    """plat_tree lists the descendants of a pid (not itself, not a sibling), a parent before its children; plat_tree_rss sums their resident KB with
    the root's, an override file naming the pid wins; plat_pstart names one process (a different one, or none, for a dead pid)."""
    p = subprocess.Popen(["sh", "-c", "sleep 30 & sleep 30; true"], stdout=subprocess.DEVNULL)
    sib = subprocess.Popen(["sleep", "30"])
    try:
        deadline = time.monotonic() + 10
        while len(plat(f"plat_tree {p.pid}").splitlines()) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        tree = [ln.split() for ln in plat(f"plat_tree {p.pid}").splitlines()]
        pids = [int(t[0]) for t in tree]
        assert len(pids) == 2 and p.pid not in pids and sib.pid not in pids
        assert all(int(t[1]) > 0 for t in tree) and int(plat(f"plat_tree_rss {p.pid}")) >= sum(int(t[1]) for t in tree)
        f = tmp_path / "rss"
        f.write_text(f"{p.pid} 12345\n")
        assert plat(f'SP2_PLAT_RSS_FILE="{f}" plat_tree_rss {p.pid}') == "12345"
        assert plat(f'SP2_PLAT_RSS_FILE="{f}" plat_tree_rss {sib.pid}') != "12345"  # a pid it does not name is measured
        started = plat(f"plat_pstart {p.pid}")
        assert started and started == plat(f"plat_pstart {p.pid}")
        p.kill()
        time.sleep(0.2)  # killed, not waited: a zombie reads as gone
        assert plat(f"plat_pstart {p.pid}") == ""
    finally:
        for q in (p, sib):
            q.kill()
            q.wait()
    assert plat(f"plat_pstart {p.pid}") == ""  # reaped


def test_a_release_runs_the_tools_it_was_prepared_with_and_no_other_checkouts(tmp_path):
    """#1091: under ~/deploy/<svc> -> sp2-<sha12> the shell tools are the release's own `.hwc-ops`, even though the main checkout's `.venv` has hwc;
    a release with none (not prepared, no venv of its own) is status 78 and the remedy, never the main checkout's version."""
    from tests.deploy_harness import ops_sh

    env = {k: v for k, v in os.environ.items() if k not in ("HWC_OPS_SH", "UV_PROJECT_ENVIRONMENT", "HWC_ROOT")}
    bare, prepared = (tmp_path / "deploy" / f"sp2-{n * 12}" for n in "ab")
    for r in (bare, prepared):
        r.mkdir(parents=True)
    shutil.copytree(ops_sh(), prepared / ".hwc-ops")
    (tmp_path / "deploy" / "sim").symlink_to(prepared)  # the service link, as launchd and the backup see it
    run = lambda root: subprocess.run(
        ["sh", "-c", f'. "{ROOT}/tools/plat.sh" || exit $?; echo "$HWC_OPS_SH"'],
        cwd=root,
        env={**env, "HWC_ROOT": str(root)},
        capture_output=True,
        text=True,
    )
    ok = run(tmp_path / "deploy" / "sim")
    assert ok.returncode == 0 and ok.stdout.strip() == f"{tmp_path / 'deploy' / 'sim'}/.hwc-ops", ok.stderr
    no = run(bare)
    assert no.returncode == 78 and "prepare" in no.stderr and not no.stdout, (no.stdout, no.stderr)
