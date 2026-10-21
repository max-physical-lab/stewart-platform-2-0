"""tools/lane-remote.sh: what runs here instead of the AWS box, and the budget guard.
No AWS call: SP2_CLOUD_STATE is a scratch dir with a fresh `alive` and a `lane` file (the box
'answers' from the cache), so the policy runs before anything would be shipped."""

import os
import subprocess
import time
from pathlib import Path

import pytest
from lane_remote_box import git

ROOT = Path(__file__).resolve().parent.parent
REMOTE = ROOT / "tools" / "lane-remote.sh"


def run(tmp: Path, *cmd: str, env_extra: dict | None = None) -> tuple[int, str, str]:
    """lane-remote.sh <fallback file> 1 <cmd…>: (exit, fallback reason, stderr)."""
    state = tmp / "state"
    state.mkdir(exist_ok=True)
    (state / "lane").write_text("i-test 192.0.2.1\n")
    (state / "alive").touch()
    fb = tmp / "fb"
    fb.write_text("")
    e = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"SP2_CLOUD_STATE": str(state)}
    e |= env_extra or {}
    r = subprocess.run(["bash", str(REMOTE), str(fb), "1", *cmd], env=e, capture_output=True, text=True, cwd=ROOT)
    return r.returncode, fb.read_text().strip(), r.stderr


@pytest.mark.parametrize("cmd", [
    ["uv", "run", "python", "-m", "host.perf"],
    ["uv", "run", "python", "-m", "space.bench"],
    ["uv", "run", "pytest", "-m", "timing", "tests/x.py"],
    ["uv", "run", "pytest", "-m", "slow and timing"],
    ["uv", "run", "python", "-m", "host.server", "8710"],
])
def test_timing_serving_and_marked_timing_commands_stay_here(tmp_path, cmd):
    code, reason, _ = run(tmp_path, *cmd)
    assert code == 0 and reason, (code, reason)


def test_the_budget_refuses_a_boot(tmp_path):
    """Spend past the budget (a high rate stands for a long run) and cloud_budget_ok says no."""
    state = tmp_path / "state"
    state.mkdir()
    now = int(time.time())
    (state / "ledger").write_text(f"i-old {now - 300} 0 {now}\n")
    r = subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; cloud_budget_ok'], capture_output=True, text=True,
                       env={**os.environ, "SP2_CLOUD_STATE": str(state), "CLOUD_RATE": "1000"})
    assert r.returncode == 1 and "budget" in r.stderr


def test_a_small_ledger_passes(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    now = int(time.time())
    (state / "ledger").write_text(f"i-old {now - 600} {now - 60} {now}\n")
    r = subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; cloud_budget_ok && cloud_spent'],
                       capture_output=True, text=True, env={**os.environ, "SP2_CLOUD_STATE": str(state)})
    assert r.returncode == 0 and float(r.stdout) < 0.4  # 9 min of box + the flat $0.18 disk line


def test_the_budget_caps_the_total_and_set_raises_it(tmp_path):
    """The budget caps the TOTAL (no period, no start: user 2026-10-21); `set` raises it. An old file's second field (a start) is ignored."""
    state = tmp_path / "state"
    state.mkdir()
    now = int(time.time())
    (state / "ledger").write_text(f"i-old {now - 7200} {now - 3600} {now}\n")  # an hour of box, an hour ago: $10
    env = {**os.environ, "SP2_CLOUD_STATE": str(state), "CLOUD_RATE": "10"}
    env.pop("CLOUD_CAP", None)
    (state / "budget").write_text(f"5 {now - 1800}\n")  # an old file with a start after that hour: it still counts
    no = subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; cloud_budget_ok'], capture_output=True, text=True, env=env)
    assert no.returncode == 1 and "cloud-budget.sh" in no.stderr
    up = subprocess.run(["sh", str(ROOT / "tools/cloud-budget.sh"), "set", "15"], capture_output=True, text=True, env=env)
    assert up.returncode == 0 and (state / "budget").read_text().split() == ["15"] and "spent in all" in up.stdout, up.stderr
    ok = subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; cloud_budget_ok && cloud_spent'], capture_output=True, text=True, env=env)
    assert ok.returncode == 0 and 10 < float(ok.stdout) < 10.1, (ok.stdout, ok.stderr)
    assert subprocess.run(["sh", str(ROOT / "tools/cloud-budget.sh"), "start", "5"], capture_output=True, text=True, env=env).returncode == 2


def lib(tmp: Path, script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-lib.sh"; {script}'], capture_output=True, text=True,
                          env={**os.environ, "SP2_CLOUD_STATE": str(tmp)})


def test_a_box_found_gone_closes_its_ledger_line_at_last_seen_plus_the_idle_stop(tmp_path):
    now = int(time.time())
    (tmp_path / "ledger").write_text(f"i-a {now - 4000} 0 {now - 1000}\n")
    (tmp_path / "lane").write_text("i-a 192.0.2.1\n")
    (tmp_path / "alive").touch()
    os.utime(tmp_path / "alive", (now - 900, now - 900))
    assert lib(tmp_path, "cloud_state_clear").returncode == 0
    _, end, seen = (tmp_path / "ledger").read_text().split()[1:]
    assert int(end) == now - 900 + 300 and int(seen) == now - 1000  # not "now": the box idled out 5 min after
    assert not (tmp_path / "lane").exists()


def test_a_gone_box_never_ends_in_the_future(tmp_path):
    now = int(time.time())
    (tmp_path / "ledger").write_text(f"i-a {now - 400} 0 {now - 10}\n")
    (tmp_path / "lane").write_text("i-a 192.0.2.1\n")
    (tmp_path / "alive").touch()
    lib(tmp_path, "cloud_state_clear")
    assert int((tmp_path / "ledger").read_text().split()[2]) <= int(time.time())


def test_concurrent_ledger_edits_lose_nothing(tmp_path):
    now = int(time.time())
    (tmp_path / "ledger").write_text("".join(f"i-{k} {now - 100} 0 {now - 100}\n" for k in range(6)))
    script = "for k in 0 1 2 3 4 5; do for r in 1 2 3 4; do (ledger_seen i-$k; ledger_open i-new$k$r) & done; done; wait"
    assert lib(tmp_path, script).returncode == 0
    rows = [ln.split() for ln in (tmp_path / "ledger").read_text().splitlines()]
    assert len(rows) == 6 + 24 and all(len(r) in (4, 5) for r in rows)  # (5: a box whose type is not known is booked at the dearest rate)
    assert all(int(r[3]) >= now - 1 for r in rows if r[0][2:].isdigit())


def test_cloud_run_without_a_key_exits_69_the_no_box_status_test_changed_retries_on(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a").write_text("a")
    git(repo, "add", "a")
    git(repo, "commit", "-qm", "a")
    e = {k: v for k, v in os.environ.items() if not k.startswith("SP2_")} | {"HOME": str(home), "SP2_CLOUD_STATE": str(tmp_path / "st")}
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-run.sh"), "--up", "@work", "true"], env=e, cwd=repo,
                       capture_output=True, text=True)
    assert r.returncode == 69, r.stderr
