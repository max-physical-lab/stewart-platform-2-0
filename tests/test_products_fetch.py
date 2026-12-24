"""tools/products-fetch.sh (#166): a fresh clone takes the newest published products over HTTPS and places them only when they are judged
fresh for this checkout. No network: the release is a directory served as file://, and the judge is a stub (a directory holding .fresh
is fresh). The shared tables (tools/products_made.py, tests/test_products_made.py) are a stand-in `uv` on the PATH."""

import hashlib
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MADE_FOR = "0123456789abcdef0123456789abcdef01234567"  # the commit products.yml judged the archive fresh for
NAME = f"products-20261203T000000Z-{MADE_FOR}.tar.gz"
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


def fetch(repo: Path, tmp: Path, base: str, *args: str, uv: str = "exit 1") -> subprocess.CompletedProcess[str]:
    """`uv`: the body of the `uv` the script finds: it sees `run python -m <module> <args>`."""
    judge = tmp / "judge.sh"
    judge.write_text(STUB_JUDGE)
    (tmp / "bin").mkdir(exist_ok=True)
    (tmp / "bin" / "uv").write_text(f'#!/bin/sh\nshift 3\necho "$1 $2" >>{tmp}/uv.log\n{uv}\n')
    (tmp / "bin" / "uv").chmod(0o755)
    env = os.environ | {"SP2_PRODUCTS_BASE": base, "SP2_PRODUCTS_JUDGE": f"sh {judge}"}
    env["PATH"] = f"{tmp}/bin:{env['PATH']}"
    return subprocess.run(
        ["sh", "tools/products-fetch.sh", *args], cwd=repo, env=env, capture_output=True, text=True, timeout=60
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


def test_commit_names_the_commit_the_published_archive_was_made_for_and_takes_nothing(tmp_path):
    """#1851: a sweep binds its products to the commit it tests; `--commit` says which commit the published archive is fresh for, from
    LATEST alone (the archive is not downloaded, nothing is judged or placed)."""
    repo = make_repo(tmp_path)
    stale_local(repo)
    out = release(tmp_path, fresh=False)
    (out / NAME).unlink()
    r = fetch(repo, tmp_path, out.as_uri(), "--commit")
    assert r.returncode == 0 and r.stdout == MADE_FOR + "\n", (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "old\n"


def test_commit_refuses_a_latest_that_names_no_commit_or_no_release(tmp_path):
    repo = make_repo(tmp_path)
    r = fetch(repo, tmp_path, (tmp_path / "no-such-release").as_uri(), "--commit")
    assert r.returncode == 1 and "no published products" in r.stderr and not r.stdout, (r.stdout, r.stderr)
    out = release(tmp_path)
    (out / "LATEST").write_text("products-20261203T000000Z-main.tar.gz\n")
    r = fetch(repo, tmp_path, out.as_uri(), "--commit")
    assert r.returncode == 1 and "names no commit" in r.stderr and not r.stdout, (r.stdout, r.stderr)


def test_the_linux_nightly_sweeps_only_a_commit_its_products_are_fresh_for():
    """#1851: products stale for main's HEAD are refused, and the sweep then tests the commit the published archive was made for, judged
    again there, not HEAD on products made for other inputs (12-22: 1,776 model-loading failures and errors). With none fresh for either,
    pytest does not run and the run says products are missing; the Node and G474 tests still run."""
    job = (ROOT / ".github" / "workflows" / "tests.yml").read_text().split("\n  linux:\n")[1].split("\n  mac:\n")[0]
    steps = job.split("\n      - ")
    at = {
        k: next(i for i, s in enumerate(steps) if needle in s)
        for k, needle in (("products", "id: products"), ("env", "uv sync --frozen"), ("pytest", "pytest-run.sh"))
    }
    products = steps[at["products"]]
    assert "sh tools/products-fetch.sh --commit" in products and "git merge-base --is-ancestor" in products
    assert "|| echo" not in products and "products missing" in products
    assert (
        at["products"] < at["env"] < at["pytest"]
    )  # the checkout may move: the environment is built for the commit tested
    assert "steps.products.outcome == 'success'" in steps[at["pytest"]]
    last = steps[-1]  # a sweep of an older commit still ends red: main's HEAD went unverified
    assert (
        last.startswith("name: Main's HEAD swept")
        and "steps.products.outputs.swept != steps.products.outputs.main" in last
    )
    assert "exit 1" in last and "not a test failure" in last
    assert all(
        "!cancelled()" in s for s in steps if "node-test.sh" in s or "firmware/g474 test" in s or s is steps[at["env"]]
    )


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _products_step() -> str:
    """The Linux job's products step as the shell script the runner runs (its `run: |` block, dedented)."""
    job = (ROOT / ".github" / "workflows" / "tests.yml").read_text().split("\n  linux:\n")[1].split("\n  mac:\n")[0]
    step = next(s for s in job.split("\n      - ") if "id: products" in s)
    block = step.split("run: |\n", 1)[1]
    return "\n".join(line[10:] for line in block.splitlines()) + "\n"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, env=os.environ | GIT_ENV, capture_output=True, text=True, check=True
    ).stdout.strip()


def _sweep(tmp: Path, fresh_for: str) -> tuple[subprocess.CompletedProcess[str], Path, str, str]:
    """A main with two commits, the older one `made` (the archive's), HEAD `main`; the archive is fresh only for the commit `fresh_for`
    names ("made", "main" or "none"; the stub judge compares the archive's .fresh-for with the checkout's HEAD). Runs the products step."""
    repo = make_repo(tmp)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "tools")
    _git(repo, "commit", "-q", "-m", "made")
    made = _git(repo, "rev-parse", "HEAD")
    (repo / "later.txt").write_text("a later commit\n")
    _git(repo, "add", "later.txt")
    _git(repo, "commit", "-q", "-m", "main")
    main = _git(repo, "rev-parse", "HEAD")
    src = tmp / "src" / "web" / "assets"
    src.mkdir(parents=True)
    (src / ".fresh-for").write_text({"made": made, "main": main}.get(fresh_for, "0" * 40))
    out = tmp / "release"
    out.mkdir()
    name = f"products-20261222T123000Z-{made}.tar.gz"
    with tarfile.open(out / name, "w:gz") as tf:
        tf.add(src, arcname="web/assets")
    (out / f"{name}.sha256").write_text(f"{hashlib.sha256((out / name).read_bytes()).hexdigest()}  {name}\n")
    (out / "LATEST").write_text(name + "\n")
    judge = tmp / "judge.sh"
    judge.write_text(
        '[ "$(cat "$1/.fresh-for" 2>/dev/null)" = "$(git rev-parse HEAD)" ] || { echo "stub judge: stale" >&2; exit 1; }\n'
    )
    env = os.environ | {
        "SP2_PRODUCTS_BASE": out.as_uri(),
        "SP2_PRODUCTS_JUDGE": f"sh {judge}",
        "GITHUB_STEP_SUMMARY": str(tmp / "summary.md"),
        "GITHUB_OUTPUT": str(tmp / "outputs"),
    }
    r = subprocess.run(
        ["bash", "-e", "-c", _products_step()], cwd=repo, env=env, capture_output=True, text=True, timeout=60
    )
    return r, repo, made, main


@pytest.mark.parametrize(
    ("fresh_for", "rc", "tested", "said"),
    [
        ("main", 0, "main", "swept main"),
        ("made", 0, "made", "products stale for main"),
        ("none", 1, "main", "::error title=products missing (not a test failure)::"),
    ],
)
def test_the_products_step_tests_main_or_the_archives_commit_or_says_products_are_missing(
    tmp_path, fresh_for, rc, tested, said
):
    """#1851, run as the runner runs it: fresh for HEAD, HEAD is tested; stale for HEAD and fresh for the archive's commit, the checkout moves
    there and the step names both (the job's last step turns that into its red); fresh for neither, the step fails as missing products with
    the checkout back at HEAD."""
    r, repo, made, main = _sweep(tmp_path, fresh_for)
    assert r.returncode == rc, (r.stdout, r.stderr)
    assert _git(repo, "rev-parse", "HEAD") == {"made": made, "main": main}[tested]
    summary = tmp_path / "summary.md"
    assert said in r.stdout + (summary.read_text() if summary.is_file() else "")
    assert (repo / "web" / "assets" / ".fresh-for").is_file() is (rc == 0)
    outputs = dict(line.split("=", 1) for line in (tmp_path / "outputs").read_text().split())
    assert outputs == {"main": main} | ({"swept": {"made": made, "main": main}[tested]} if rc == 0 else {})


TAKE = '[ "$1 $2" = "tools.products_made take" ] && touch "$3/.fresh"'
REPAIRABLE = '[ "$1 $2" = "source.assetsfresh --repairable" ] && exit 0\n'


def test_a_copy_stale_in_the_shared_tables_alone_is_placed_with_them(tmp_path):
    repo = make_repo(tmp_path)
    r = fetch(repo, tmp_path, release(tmp_path, fresh=False).as_uri(), uv=TAKE)
    assert r.returncode == 0 and "placed" in r.stdout, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "peer\n"


def test_without_repair_nothing_is_measured(tmp_path):
    repo = make_repo(tmp_path)
    r = fetch(repo, tmp_path, release(tmp_path, fresh=False).as_uri(), uv=REPAIRABLE)
    assert r.returncode == 1 and not (repo / "web" / "assets").exists(), (r.stdout, r.stderr)
    assert "remake" not in (tmp_path / "uv.log").read_text()


def test_repair_measures_the_stale_tables_in_the_placed_copy(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    remake = REPAIRABLE + '[ "$1 $2" = "tools.products_made remake" ] && touch web/assets/.fresh'
    r = fetch(repo, tmp_path, release(tmp_path, fresh=False).as_uri(), "--repair", uv=remake)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "peer\n"


def test_a_repair_that_fails_leaves_what_was_here(tmp_path):
    repo = make_repo(tmp_path)
    stale_local(repo)
    r = fetch(repo, tmp_path, release(tmp_path, fresh=False).as_uri(), "--repair", uv=REPAIRABLE + "exit 1")
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert (repo / "web" / "assets" / "rig.json").read_text() == "old\n"
    assert (repo / "cad" / "out" / "old.pdf").exists() and not (repo / "cad" / "out" / "moving_plate.pdf").exists()


def test_a_copy_only_a_build_makes_fresh_is_not_placed_for_a_repair(tmp_path):
    repo = make_repo(tmp_path)
    r = fetch(repo, tmp_path, release(tmp_path, fresh=False).as_uri(), "--repair")
    assert r.returncode == 1 and not (repo / "web" / "assets").exists(), (r.stdout, r.stderr)
    assert "remake" not in (tmp_path / "uv.log").read_text()
