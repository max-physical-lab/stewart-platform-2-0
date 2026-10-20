"""The build products reach the box through S3 (tools/cloud-s3.sh, cloud-store.sh s3get): this machine puts only
what the bucket lacks, straight to it and never down the job's ssh pipe; the box fetches. Runs against the
fake box of lane_remote_box.py, whose `aws` is a directory (FAKE_DIR/s3)."""

import json
import shutil
import subprocess

from lane_remote_box import ROOT, Box


def _assets(b: Box) -> None:
    a = b.repo / "web" / "assets"
    a.mkdir(parents=True)
    (b.repo / "cad" / "out").mkdir(parents=True)
    for n in ("one", "two", "three"):
        (a / f"{n}.json").write_text(n * 500)
    (b.repo / "cad" / "out" / "plate.step").write_text("step" * 100)


def _s3(b: Box, sub: str = "objects") -> list[str]:
    d = b.fake / "s3" / sub
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


def test_assets_go_to_s3_once_and_the_box_fetches_them(tmp_path):
    b = Box(tmp_path)
    _assets(b)
    code, reason, err = b.run("echo", FAKE_ASSETS="1")
    assert (code, reason) == (0, ""), err
    assert b.count("s3put") == 5 and len(_s3(b)) == 4 and b.count("upload") == 0, err  # 4 objects + the manifest; nothing down ssh
    (man,) = _s3(b, "manifests")
    j = json.loads((b.fake / "s3" / "manifests" / man).read_text())
    assert sorted(j["files"]) == ["cad/out/plate.step", "web/assets/one.json", "web/assets/three.json", "web/assets/two.json"]
    assert j["files"]["web/assets/one.json"]["size"] == 1500
    objects = b.fake / "boxhome" / "assets" / "objects"
    assert len(list(objects.iterdir())) == 4
    assert (b.fake / "boxhome" / "assets" / man.removesuffix(".json") / "web" / "assets" / "two.json").read_text() == "two" * 500


def test_a_set_that_differs_by_one_file_sends_that_file_and_a_known_set_sends_nothing(tmp_path):
    b = Box(tmp_path)
    _assets(b)
    assert b.run("echo", FAKE_ASSETS="1")[0] == 0
    (b.repo / "web" / "assets" / "two.json").write_text("changed" * 100)
    code, reason, err = b.run("echo", FAKE_ASSETS="1")
    assert (code, reason) == (0, ""), err
    assert b.count("s3put") == 5 + 2 and len(_s3(b)) == 5 and b.count("upload") == 0, err  # one object + a manifest
    code, reason, err = b.run("echo", FAKE_ASSETS="1")  # unchanged: the box has the set, nothing to do
    assert (code, reason) == (0, "") and b.count("s3put") == 7, err
    # a fresh box (no ~/assets) and the set already in S3: zero bytes from here
    shutil.rmtree(b.fake / "boxhome" / "assets")
    n = b.count("s3put")
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_LANE_TRACE="1")
    assert (code, reason) == (0, "") and b.count("s3put") == n and "all objects are in S3 (sent 0 bytes)" in err, err
    assert len(list((b.fake / "boxhome" / "assets" / "objects").iterdir())) == 4  # the box fetched the current set from S3


def test_s3_unreachable_fails_the_ship_it_does_not_fall_back_to_the_tar_over_ssh(tmp_path):
    b = Box(tmp_path)
    _assets(b)
    code, reason, err = b.run("echo", FAKE_ASSETS="1", FAKE_S3_FAIL="1", SP2_S3_RETRY="0")
    assert "shipping to the box failed" in reason and b.count("upload") == 0 and b.count("run") == 0, (code, reason, err)
    assert "SP2_SHIP_LEGACY=1 sends them over ssh" in err, err


def test_the_legacy_switch_skips_s3(tmp_path):
    b = Box(tmp_path)
    _assets(b)
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_SHIP_LEGACY="1")
    assert (code, reason) == (0, "") and b.count("upload") == 1 and b.count("s3put") == 0, err


def test_a_changed_file_is_never_stored_under_the_wrong_sha(tmp_path):
    """s3_put hashes the file again before it uploads: content that changed since the manifest must not poison the key."""
    b = Box(tmp_path)
    f = tmp_path / "f"
    f.write_text("now")
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-s3.sh"), "put", "0" * 64, str(f)], env=b.env, capture_output=True, text=True)
    assert r.returncode != 0 and "changed since its manifest" in r.stderr and _s3(b) == []


def _publish(b: Box) -> str:
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-publish.sh"), str(b.repo)], env=b.env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_a_queued_set_is_shipped_as_it_was_not_as_the_tree_is_now(tmp_path):
    """cloud-run --assets <set> (a batch job's spec): the box gets the products the job was queued with, this tree's files are
    not read and nothing is uploaded, however much the tree changed while the job waited."""
    b = Box(tmp_path)
    _assets(b)
    ah = _publish(b)
    n = b.count("s3put")
    (b.repo / "web" / "assets" / "two.json").write_text("changed-after-queueing")
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_SHIP_AH=ah)
    assert (code, reason) == (0, ""), err
    assert b.count("s3put") == n and b.count("upload") == 0, err  # no new object, no manifest
    got = b.fake / "boxhome" / "assets" / ah / "web" / "assets" / "two.json"
    assert got.read_text() == "two" * 500  # the queued content, not the edited file


def test_a_queued_set_that_s3_does_not_have_fails_the_ship_loudly(tmp_path):
    b = Box(tmp_path)
    _assets(b)
    code, reason, err = b.run("echo", FAKE_ASSETS="1", SP2_SHIP_AH="f" * 16)
    assert "shipping to the box failed" in reason and b.count("run") == 0 and "not in S3" in err, (code, reason, err)
