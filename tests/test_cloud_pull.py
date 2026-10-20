"""tools/cloud-publish.sh and tools/cloud-pull.sh: a job's build products as a manifest + objects in S3, and a checkout
materialized from them. Runs the real scripts against the fake `aws` (a directory) of lane_remote_box.py."""

import os
import subprocess
import time

from lane_remote_box import ROOT, Box

TOOLS = ROOT / "tools"


def _products(d, extra=""):
    (d / "web" / "assets" / "meshes").mkdir(parents=True)
    (d / "cad" / "out").mkdir(parents=True)
    for n in ("a.json", "b.json", "meshes/c.stl"):
        (d / "web" / "assets" / n).write_text(n * 300 + extra)
    (d / "cad" / "out" / "plate.step").write_text("step" * 200)


def _sh(b: Box, script, *args, **env):
    return subprocess.run(["bash", str(TOOLS / script), *map(str, args)], env=b.env | env, capture_output=True, text=True, timeout=60)


def _publish(b, d, *args):
    r = _sh(b, "cloud-publish.sh", d, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_publish_then_pull_main_reproduces_the_products_and_a_second_pull_fetches_nothing(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src, "--as", "main", "--sha", "abc123", "--job", "j1")
    s3 = b.fake / "s3"
    assert len(ah) == 16 and (s3 / "manifests" / f"{ah}.json").exists() and len(list((s3 / "objects").iterdir())) == 4
    assert f'"ah":"{ah}"' in (s3 / "pointers" / "main.json").read_text()
    puts = b.count("s3put")
    assert _publish(b, src) == ah and b.count("s3put") == puts  # again: nothing goes up (known, and the manifest is there)

    dst = tmp_path / "dst"
    dst.mkdir()
    r = _sh(b, "cloud-pull.sh", "main", "--to", dst)
    assert r.returncode == 0 and "4 to fetch" in r.stdout, r.stderr
    for p in ("web/assets/a.json", "web/assets/meshes/c.stl", "cad/out/plate.step"):
        assert (dst / p).read_bytes() == (src / p).read_bytes()
    r = _sh(b, "cloud-pull.sh", "main", "--to", dst)
    assert "4 already here, 0 to fetch" in r.stdout, r.stdout
    (dst / "web/assets/b.json").write_text("corrupt")
    (dst / "web/assets/a.json").unlink()
    r = _sh(b, "cloud-pull.sh", ah, "--to", dst)  # by hash
    assert "2 to fetch" in r.stdout and (dst / "web/assets/b.json").read_bytes() == (src / "web/assets/b.json").read_bytes()
    assert not list(dst.rglob("*.pull.tmp"))


def test_a_checkout_pulled_from_main_ships_zero_bytes(tmp_path):
    """The point of the manifest: a worktree that copied main's products resolves to a set S3 has."""
    b = Box(tmp_path)
    main = tmp_path / "main"
    _products(main)
    _publish(b, main, "--as", "main")
    puts = b.count("s3put")
    _products(b.repo)
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_LANE_TRACE="1")
    assert (code, reason) == (0, ""), err
    assert b.count("s3put") == puts and "sent 0 bytes" in err and b.count("upload") == 0, err
    assert len(list((b.fake / "boxhome" / "assets" / "objects").iterdir())) == 4  # the box fetched them from S3


def test_a_job_id_resolves_to_the_set_its_status_names(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    j = b.fake / "s3" / "jobs" / "lane-1"
    j.mkdir(parents=True)
    (j / "status.json").write_text(f'{{"id":"lane-1","exit":0,"assets":"{ah}"}}\n')
    (b.fake / "s3" / "jobs" / "lane-2").mkdir()
    (b.fake / "s3" / "jobs" / "lane-2" / "status.json").write_text('{"id":"lane-2","exit":0}\n')
    dst = tmp_path / "dst"
    dst.mkdir()
    assert _sh(b, "cloud-pull.sh", "lane-1", "--to", dst).returncode == 0 and (dst / "cad/out/plate.step").exists()
    r = _sh(b, "cloud-pull.sh", "lane-2", "--to", dst)
    assert r.returncode == 1 and "published no build products" in r.stderr


def test_a_file_changed_here_since_the_ship_is_not_overwritten(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    dst = tmp_path / "dst"
    _products(dst, extra="mine")  # same names, other content
    os.utime(dst / "web/assets/a.json", (time.time() + 100, time.time() + 100))  # edited after the ship
    old = 1_000_000_000
    for p in dst.rglob("*"):
        if p.is_file() and p.name != "a.json":
            os.utime(p, (old, old))
    r = _sh(b, "cloud-pull.sh", ah, "--to", dst, "--since", int(time.time()), "--alt", "design/out/cloud/x")
    assert r.returncode == 0 and "a.json changed here since the ship" in r.stderr, r.stderr
    assert (dst / "web/assets/a.json").read_text().endswith("mine")
    assert (dst / "design/out/cloud/x/web/assets/a.json").read_bytes() == (src / "web/assets/a.json").read_bytes()
    assert (dst / "web/assets/b.json").read_bytes() == (src / "web/assets/b.json").read_bytes()  # the others: replaced


def test_publish_if_changed_says_nothing_when_the_job_wrote_no_products(tmp_path):
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    assert _publish(b, src, "--if-changed", ah) == ""
    (src / "web/assets/a.json").write_text("new")
    assert _publish(b, src, "--if-changed", ah) not in ("", ah)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _publish(b, empty) == ""


def test_a_forwarded_job_that_published_products_pulls_them_instead_of_copying_them_back(tmp_path):
    """The job's status names the set it published: lane-remote pulls it (SP2_PULL_WAIT=1 waits) and the products
    are not part of the ordinary results. A file the caller changed since the ship is kept."""
    b = Box(tmp_path)
    src = tmp_path / "src"
    _products(src)
    ah = _publish(b, src)
    b.put_back("out.txt", "result\n")
    code, reason, err = b.run("echo", FAKE_STATUS_ASSETS=ah, SP2_PULL_WAIT="1")
    assert (code, reason) == (0, ""), err
    assert (b.repo / "out.txt").read_text() == "result\n"
    assert (b.repo / "web/assets/meshes/c.stl").read_bytes() == (src / "web/assets/meshes/c.stl").read_bytes(), err
    assert (b.repo / "cad/out/plate.step").exists() and "to fetch" in err
