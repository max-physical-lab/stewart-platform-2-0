"""The two lane bugs of docs/pitfalls.md#lane-pull-tie, fixed: what came back "changed here since the ship" is decided by content against what the ship
carried (never a whole-second mtime tie), and a lane that starts while the previous lane's background pull is still filling the checkout waits for
it (tools/cloud-pullwait.sh) instead of snapshotting half-pulled build products. Runs the real scripts against the fake box of lane_remote_box.py."""

import hashlib
import os
import subprocess
import time

from lane_remote_box import ROOT, Box
from test_cloud_pull import _products, _publish, _sh

OLD = 1_000_000_000
WAIT = ROOT / "tools" / "cloud-pullwait.sh"


def _shipped(d, to):
    """The manifest a ship of d would have made: '<sha256>  <path>' for the build products."""
    rows = sorted(str(p.relative_to(d)) for n in ("web/assets", "cad/out") for p in (d / n).rglob("*") if p.is_file())
    to.write_text("".join(f"{hashlib.sha256((d / r).read_bytes()).hexdigest()}  {r}\n" for r in rows))
    return to


def _touch(p, t):
    os.utime(p, (t, t))


# --- 1. the tie: content decides ---------------------------------------------------------------------------------------------------------------


def test_a_product_written_in_the_ships_own_second_is_what_was_shipped_and_is_replaced(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    dst = tmp_path / "dst"
    _products(dst, extra="mine")  # what the caller had when it shipped (and the job rebuilt)
    ship = _shipped(dst, tmp_path / "ship.manifest")
    now = int(time.time())
    for p in dst.rglob("*"):
        if p.is_file():
            _touch(p, now)  # the ship's own second ...
    _touch(dst / "web/assets/a.json", now + 100)  # ... or a clock ahead of it: the content is the shipped content
    r = _sh(b, "cloud-pull.sh", ah, "--to", dst, "--ship", ship, "--since", now, "--alt", "design/out/cloud/x")
    assert r.returncode == 0 and "changed here" not in r.stderr, r.stderr
    for n in ("web/assets/a.json", "web/assets/b.json", "web/assets/meshes/c.stl", "cad/out/plate.step"):
        assert (dst / n).read_bytes() == (src / n).read_bytes(), n
    assert not (dst / "design").exists() and not ship.exists()  # the pull consumed the manifest


def test_a_product_that_differs_from_what_was_shipped_is_kept_whatever_its_mtime(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    dst = tmp_path / "dst"
    _products(dst, extra="mine")
    (dst / "web/assets/meshes/c.stl").unlink()
    ship = _shipped(dst, tmp_path / "ship.manifest")
    (dst / "web/assets/a.json").write_text("edited here")  # an edit with its mtime put back
    _touch(dst / "web/assets/a.json", OLD)
    (dst / "web/assets/meshes/c.stl").write_text("made here")  # the ship did not have it
    _touch(dst / "web/assets/meshes/c.stl", OLD)
    r = _sh(b, "cloud-pull.sh", ah, "--to", dst, "--ship", ship, "--alt", "design/out/cloud/x")
    assert r.returncode == 0 and "a.json changed here" in r.stderr and "c.stl changed here" in r.stderr, r.stderr
    assert (dst / "web/assets/a.json").read_text() == "edited here" and (dst / "web/assets/meshes/c.stl").read_text() == "made here"
    for n in ("web/assets/a.json", "web/assets/meshes/c.stl"):
        assert (dst / "design/out/cloud/x" / n).read_bytes() == (src / n).read_bytes()
    for n in ("web/assets/b.json", "cad/out/plate.step"):
        assert (dst / n).read_bytes() == (src / n).read_bytes() and not (dst / "design/out/cloud/x" / n).exists()


def test_without_a_ship_manifest_the_pull_keeps_only_what_is_strictly_newer_than_the_snapshot(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    dst = tmp_path / "dst"
    _products(dst, extra="mine")
    since = int(time.time())
    for p in dst.rglob("*"):
        if p.is_file():
            _touch(p, since)  # the snapshot's own second: not an edit since
    _touch(dst / "web/assets/b.json", since + 1)
    r = _sh(b, "cloud-pull.sh", ah, "--to", dst, "--since", since, "--alt", "design/out/cloud/x")
    assert r.stderr.count("changed here") == 1 and "b.json changed here" in r.stderr, r.stderr
    assert (dst / "web/assets/a.json").read_bytes() == (src / "web/assets/a.json").read_bytes()
    assert (dst / "web/assets/b.json").read_text().endswith("mine")


def test_copy_back_does_not_overwrite_what_changed_here_since_the_ship(tmp_path):
    b = Box(tmp_path)
    (b.repo / ".git/info/exclude").write_text("mine.txt\nold.txt\n")  # not in the snapshot: the clock decides
    (b.repo / "mine.txt").write_text("mine\n")
    _touch(b.repo / "mine.txt", time.time() + 100)  # edited "after the ship": its mtime is ahead of it
    (b.repo / "old.txt").write_text("old\n")  # untouched since long before: the job's copy wins
    _touch(b.repo / "old.txt", OLD)
    for n in ("mine.txt", "old.txt", "new.txt"):
        b.put_back(n, "from the box\n")
    code, _, err = b.run("echo")
    assert code == 0, err
    assert (b.repo / "mine.txt").read_text() == "mine\n" and "mine.txt changed here" in err
    assert next((b.repo / "design/out/cloud").glob("work-*/mine.txt")).read_text() == "from the box\n"
    assert (b.repo / "old.txt").read_text() == "from the box\n" and (b.repo / "new.txt").read_text() == "from the box\n"


def test_copy_back_replaces_a_file_that_is_the_snapshots_whatever_its_mtime(tmp_path):
    """An edit made just before the lane (the same second as the ship, or a clock ahead) is in the snapshot the job ran on: the job's copy is its descendant."""
    b = Box(tmp_path)
    (b.repo / "a.txt").write_text("edited just before\n")
    (b.repo / "u.txt").write_text("untracked, just before\n")
    for n in ("a.txt", "u.txt"):
        _touch(b.repo / n, time.time() + 100)
        b.put_back(n, "from the box\n")
    code, _, err = b.run("echo")
    assert code == 0 and "changed here" not in err, err
    assert (b.repo / "a.txt").read_text() == "from the box\n" and (b.repo / "u.txt").read_text() == "from the box\n"


def test_a_lane_replaces_products_written_just_before_it_with_the_jobs_rebuild(tmp_path):
    """The reported case: constrain, then a lane in the same second. The checkout's stewart.xml was shipped as it was, the job rebuilt it."""
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    _products(b.repo, extra="built a second ago")
    for p in b.repo.rglob("*"):
        if p.is_file() and ".git" not in p.parts:
            _touch(p, time.time() + 100)
    code, reason, err = b.run("echo", FAKE_STATUS_ASSETS=ah, SP2_PULL_WAIT="1")
    assert (code, reason) == (0, ""), err
    assert "changed here" not in err and not (b.repo / "design").exists(), err
    for n in ("web/assets/a.json", "web/assets/meshes/c.stl", "cad/out/plate.step"):
        assert (b.repo / n).read_bytes() == (src / n).read_bytes(), n
    assert not list((b.state).glob("pull-ship-*"))  # the pull consumed its copy of the manifest


def test_a_product_made_here_during_the_job_is_kept_and_the_next_lane_says_so(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    hook = f"mkdir -p {b.repo}/web/assets; echo mine > {b.repo}/web/assets/a.json"  # the caller's own, made while the job ran
    code, _, err = b.run("echo", FAKE_STATUS_ASSETS=ah, FAKE_RUN_HOOK=hook, FAKE_S3_SLEEP="1")
    assert code == 0, err
    code, _, err = b.run("echo")  # starts while the pull is running: waits, then tells what the pull kept
    assert code == 0 and "waiting for the pull" in err and "a.json changed here since the ship" in err, err
    assert (b.repo / "web/assets/a.json").read_text() == "mine\n"
    assert (next((b.repo / "design/out/cloud").glob("work-*/web/assets/a.json"))).read_bytes() == (src / "web/assets/a.json").read_bytes()


# --- 2. the race: the next lane waits for the pull --------------------------------------------------------------------------------------------


def test_the_next_lane_waits_for_the_background_pull_and_snapshots_the_finished_products(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    seen = b.fake / "seen"
    t0 = time.monotonic()
    code, _, err = b.run("echo", FAKE_STATUS_ASSETS=ah, FAKE_S3_SLEEP="4")  # no SP2_PULL_WAIT: the pull goes on in the background
    assert code == 0, err
    assert not (b.repo / "cad/out/plate.step").exists() and time.monotonic() - t0 < 3.5  # (still coming: the lane did not wait for it)
    t = time.monotonic()
    code, _, err = b.run("echo", FAKE_SHIP_HOOK=f"find web cad -type f 2>/dev/null | sort > {seen}")
    assert code == 0 and "waiting for the pull" in err, err
    assert time.monotonic() - t >= 1.5  # it waited for the rest of the 4 s the downlink took
    assert seen.read_text().split() == ["cad/out/plate.step", "web/assets/a.json", "web/assets/b.json", "web/assets/meshes/c.stl"]  # no half-pulled file, no .pull.tmp
    assert not list(b.state.glob("pull-active/*"))


def _bash(script, **env):
    return subprocess.run(["bash", "-c", f". {WAIT}; {script}"], env=os.environ | env, capture_output=True, text=True, timeout=30)


def test_a_marker_of_a_dead_or_foreign_process_does_not_hold_a_lane(tmp_path):
    d = tmp_path / "co"
    d.mkdir()
    state = {"CLOUD_STATE": str(tmp_path / "st")}
    done = subprocess.Popen(["true"])
    done.wait()
    sleeper = subprocess.Popen(["sleep", "30"])  # alive, but not a cloud-pull (the pid was reused)
    try:
        for pid in (done.pid, sleeper.pid):
            _bash(f"pull_mark {d} {pid} -", **state)
        t = time.monotonic()
        r = _bash(f"cloud_pull_wait {d}", **state)
        assert r.returncode == 0 and r.stderr == "" and time.monotonic() - t < 1.5
        assert not list((tmp_path / "st/pull-active").iterdir())  # swept
    finally:
        sleeper.kill()


def test_a_pull_that_outlasts_the_limit_is_gone_on_without(tmp_path):
    d = tmp_path / "co"
    d.mkdir()
    fake = tmp_path / "cloud-pull-fake.sh"
    fake.write_text("sleep 20\n")
    p = subprocess.Popen(["bash", str(fake)])
    try:
        state = {"CLOUD_STATE": str(tmp_path / "st"), "SP2_PULL_WAIT_MAX_S": "1"}
        _bash(f"pull_mark {d} {p.pid} -", **state)
        t = time.monotonic()
        r = _bash(f"cloud_pull_wait {d}", **state)
        assert r.returncode == 0 and "still running after 1 s" in r.stderr and time.monotonic() - t < 5
    finally:
        p.kill()
