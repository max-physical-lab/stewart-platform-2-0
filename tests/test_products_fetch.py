"""tools/products-fetch.sh (#166): a fresh clone takes the newest published products over HTTPS and places them only when they are judged
fresh for this checkout. No network: the release is a directory served as file://, and the judge is a stub (a directory holding .fresh
is fresh)."""

import hashlib
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "products-20261203T000000Z-0123456789abcdef0123456789abcdef01234567.tar.gz"
STUB_JUDGE = '#!/bin/sh\n[ -e "$1/.fresh" ] && exit 0\necho "stub judge: $1 is stale" >&2\nexit 1\n'


def make_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "web").mkdir()
    shutil.copy(ROOT / "tools" / "products-fetch.sh", repo / "tools" / "products-fetch.sh")
    return repo


def stale_local(repo: Path) -> None:
    (repo / "web" / "assets").mkdir(parents=True)
    (repo / "web" / "assets" / "rig.json").write_text("old\n")
    (repo / "cad" / "out").mkdir(parents=True)
    (repo / "cad" / "out" / "old.pdf").write_text("old\n")


def release(tmp: Path, *, fresh: bool = True, extra: str | None = None, digest: str | None = None) -> Path:
    """A release directory: LATEST, the archive of web/assets and cad/out (web/assets/.fresh when `fresh`), its .sha256."""
    src = tmp / "src"
    (src / "web" / "assets").mkdir(parents=True)
    (src / "cad" / "out").mkdir(parents=True)
    (src / "web" / "assets" / "rig.json").write_text("peer\n")
    (src / "cad" / "out" / "moving_plate.pdf").write_text("pdf\n")
    if fresh:
        (src / "web" / "assets" / ".fresh").write_text("")
    if extra:
        (src / extra).write_text("outside\n")
    out = tmp / "release"
    out.mkdir()
    archive = out / NAME
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(src / "web" / "assets", arcname="web/assets")
        tf.add(src / "cad" / "out", arcname="cad/out")
        if extra:
            tf.add(src / extra, arcname=extra)
    sha = digest or hashlib.sha256(archive.read_bytes()).hexdigest()
    (out / f"{NAME}.sha256").write_text(f"{sha}  {NAME}\n")
    (out / "LATEST").write_text(NAME + "\n")
    return out


def fetch(repo: Path, tmp: Path, base: str) -> subprocess.CompletedProcess[str]:
    judge = tmp / "judge.sh"
    judge.write_text(STUB_JUDGE)
    env = os.environ | {"SP2_PRODUCTS_BASE": base, "SP2_PRODUCTS_JUDGE": f"sh {judge}"}
    return subprocess.run(
        ["sh", "tools/products-fetch.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60
    )


def test_a_fresh_local_copy_is_kept_and_nothing_is_fetched(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "web" / "assets").mkdir(parents=True)
    (repo / "web" / "assets" / ".fresh").write_text("")
    r = fetch(repo, tmp_path, "file:///nonexistent")
    assert r.returncode == 0 and "nothing fetched" in r.stdout, (r.stdout, r.stderr)


def test_the_newest_fresh_archive_replaces_the_stale_local_copy(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    r = fetch(repo, tmp_path, release(tmp_path).as_uri())
    assert r.returncode == 0 and "placed" in r.stdout, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / ".fresh").exists() and (
        repo / "web" / "assets" / "rig.json"
    ).read_text() == "peer\n"
    assert (repo / "cad" / "out" / "moving_plate.pdf").read_text() == "pdf\n" and not (
        repo / "cad" / "out" / "old.pdf"
    ).exists()
    assert not list((repo / "design" / "out").glob(".products-fetch.*"))  # the staging dir is removed


def test_a_checksum_mismatch_places_nothing(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    r = fetch(repo, tmp_path, release(tmp_path, digest="0" * 64).as_uri())
    assert r.returncode == 1 and "not placed" in r.stderr, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "old\n"


def test_a_stale_fetched_copy_is_not_placed(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    r = fetch(repo, tmp_path, release(tmp_path, fresh=False).as_uri())
    assert r.returncode == 1 and "not fresh for this checkout" in r.stderr, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "old\n"


def test_no_published_release_is_a_clean_failure(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    r = fetch(repo, tmp_path, (tmp_path / "no-such-release").as_uri())
    assert r.returncode == 1 and "no published products" in r.stderr, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "old\n"


def test_an_archive_with_a_path_outside_the_products_is_refused(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    r = fetch(repo, tmp_path, release(tmp_path, extra="evil.txt").as_uri())
    assert r.returncode == 1 and "outside web/assets and cad/out" in r.stderr, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "old\n" and not (repo / "evil.txt").exists()
