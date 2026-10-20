"""A queued job's products are the snapshot taken at add, never the checkout's files at start. The pinned path is end to end (add, change
the checkout, run: the box gets the add-time set); a job with NO snapshot (an old tool queued it, imported rows) is held, not run on whatever the
checkout holds now (that failed the disturbance jobs, "41f88830 vs 85f6b4a5"); and a snapshot S3 no longer has is an infrastructure failure
(exit 66: held, no retry, no failure recorded), not a job failure and not a ship to be retried."""

import subprocess

from batch_driver import BATCH, ROOT, Batch, Run
from lane_remote_box import Box
from test_cloud_queue import _repo
from test_lane_remote_s3 import _assets, _publish

PUB = 'echo "$1" >> "$PUB_LOG"; echo set0123abcd\n'


def _unpinned(b, repo, sha, id="dj1", cmd="u"):
    """A row as the old tools' import wrote it: no asset hash."""
    with b.journal.open("a") as f:
        f.write(f"0\tadd\t{id}\ttest\t{sha}\t2\t5\tout\t{cmd}\t{repo}\t1\t-\t-\n")


def _pinned_env(tmp_path):
    pub = tmp_path / "pub.sh"
    pub.write_text(PUB)
    return {"SP2_BATCH_SNAPSHOT": "1", "SP2_BATCH_PUBLISH": str(pub), "PUB_LOG": str(tmp_path / "pub.log")}


# --- a spec without its products is not started as if it had them ---------------------------------------------------------------------------


def test_a_job_with_no_product_snapshot_is_held_and_a_pinned_one_runs(tmp_path):
    repo, sha = _repo(tmp_path / "repo")
    b = Batch(tmp_path)
    env = _pinned_env(tmp_path)
    _unpinned(b, repo, sha)
    assert b.sh("add", "--dir", str(repo), "test", "HEAD", "2", "5", "out", "p", env=env).returncode == 0
    r = Run(b, env=env)
    r.step()
    assert [s[0] for s in b.starts()] == ["j1"], b.starts()  # the pinned one only
    assert [e[2] for e in b.events_of("hold")] == ["dj1"]
    r.finish("p")
    out = r.drain()
    assert "HOLD dj1" in out and "no product snapshot" in out and "edit dj1 --pin" in out, out
    assert [e[2] for e in b.events_of("done")] == ["j1"] and b.ev("S") == [["S", "2", "p"]]  # nothing of dj1 ever ran, nothing failed


def test_an_unpinned_job_runs_when_the_operator_says_so_and_the_log_says_it_is_unpinned(tmp_path):
    repo, sha = _repo(tmp_path / "repo")
    b = Batch(tmp_path)
    _unpinned(b, repo, sha)
    r = Run(b, env={"SP2_BATCH_SNAPSHOT": "1", "SP2_BATCH_UNPINNED": "run"})
    r.step()
    assert [s[0] for s in b.starts()] == ["dj1"]
    out = r.drain(finishing=True)
    assert "WARNING dj1 is UNPINNED" in out and not b.events_of("hold"), out


def test_edit_pin_snapshots_the_checkout_again_at_the_same_commit(tmp_path):
    repo, sha = _repo(tmp_path / "repo")
    b = Batch(tmp_path)
    _unpinned(b, repo, sha)
    r = b.sh("edit", "dj1", "--pin", env=_pinned_env(tmp_path))
    assert r.returncode == 0, r.stderr
    row = b.events_of("add")[-1]
    assert row[2] == "j1" and row[4] == sha and row[12] == "set0123abcd" and [e[2] for e in b.events_of("cancel")] == ["dj1"]


# --- the products are gone from S3: infrastructure, once, loudly -----------------------------------------------------------------------------


def test_exit_66_holds_the_job_without_a_failure_a_retry_or_a_pause(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "gone:a")
    b.add("b", 2, 5, "b")
    r = Run(b)
    r.step()
    r.exited("gone:a")
    r.step()
    r.step()
    r.finish("b")
    out = r.drain(finishing=True)
    assert [e[2] for e in b.events_of("hold")] == ["j1"], out
    assert [e[2] for e in b.events_of("done")] == ["j2"]  # no done event for j1: not a failure, nothing learned from it
    assert [x[2] for x in b.ev("S")] == ["gone:a", "b"], b.ev("S")  # started once: no retry
    assert "INFRA FAILURE, not the job's" in out and "SET-GONE" in out and "retried" not in out, out
    assert (b.run_dir() / "j1.gone.log").exists()


def _cloud_run(box, ah, **env):
    return subprocess.run(["bash", str(ROOT / "tools" / "cloud-run.sh"), "--up", "--allow-tests", "-w", "1", "--assets", ah, "@work", "echo hi"],
                          env=box.env | {"FAKE_ASSETS": "1"} | env, cwd=box.repo, capture_output=True, text=True, timeout=90)


def _published(tmp_path):
    box = Box(tmp_path)
    _assets(box)
    ah = _publish(box)
    return box, ah


def test_a_set_whose_object_is_gone_from_s3_fails_the_start_as_66_and_is_not_retried(tmp_path):
    box, ah = _published(tmp_path)
    gone = sorted((box.fake / "s3" / "objects").iterdir())[0]
    gone.unlink()
    r = _cloud_run(box, ah)
    assert r.returncode == 66 and "@@SP2 unavailable=gone" in r.stderr and "SET-GONE" in r.stderr, (r.stdout, r.stderr)
    assert f"first objects/{gone.name}" in r.stderr and "1 missing" in r.stderr
    assert (box.fake / "log").read_text().count("HAVE-CODE") == 1 and box.count("run") == 0  # one try: a set does not come back


def test_a_manifest_gone_from_s3_is_66_too(tmp_path):
    box, _ = _published(tmp_path)
    r = _cloud_run(box, "f" * 16)
    assert r.returncode == 66 and f"manifests/{'f' * 16}.json" in r.stderr, r.stderr


def test_a_link_that_is_down_is_not_a_gone_set(tmp_path):
    """"S3 did not answer" is the box/network kind of failure: retried, 69, no SET-GONE."""
    box, ah = _published(tmp_path)
    sorted((box.fake / "s3" / "objects").iterdir())[0].unlink()
    r = _cloud_run(box, ah, FAKE_S3_HEAD_FAIL="1")
    assert r.returncode == 69 and "@@SP2 unavailable=ship" in r.stderr and "SET-GONE" not in r.stderr, r.stderr
    assert (box.fake / "log").read_text().count("HAVE-CODE") == 3


# --- the point: the checkout changes after the add ------------------------------------------------------------------------------------------


def test_a_job_added_then_the_dir_changes_ships_the_add_time_products(tmp_path):
    (tmp_path / "bx").mkdir()
    (tmp_path / "bt").mkdir()
    box = Box(tmp_path / "bx")
    _assets(box)
    bt = Batch(tmp_path / "bt")
    (box.state / "vcpu").write_text("8\n")
    wrapper = tmp_path / "run.sh"
    wrapper.write_text(f'#!/bin/bash\nexec bash {ROOT}/tools/cloud-run.sh --up --allow-tests "$@"\n')  # the real cloud-run against the fake box
    env = bt.env | box.env | {"SP2_CLOUD_STATE": str(box.state), "SP2_BATCH_RUN": str(wrapper), "SP2_BATCH_SNAPSHOT": "1",
                              "SP2_BATCH_POLL": "0.2", "FAKE_ASSETS": "1"}
    r = subprocess.run(["bash", str(BATCH), "add", "--dir", str(box.repo), "o", "HEAD", "1", "5", "", "echo hi"], env=env, cwd=ROOT,
                       capture_output=True, text=True, timeout=90)
    assert r.returncode == 0 and "products " in r.stdout, r.stderr
    (row,) = [ln.split("\t") for ln in bt.journal.read_text().splitlines() if "\tadd\t" in ln]
    ah = row[12]
    assert len(ah) == 16
    (box.repo / "web" / "assets" / "two.json").write_text("changed after the add")  # new assets installed in the checkout while the job waited
    (box.repo / "web" / "assets" / "new.json").write_text("not there at add")
    r = subprocess.run(["bash", str(BATCH), "run"], env=env, cwd=ROOT, capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr
    (done,) = [ln.split("\t") for ln in bt.journal.read_text().splitlines() if "\tdone\t" in ln]
    assert done[3] == "0", r.stdout
    assets = box.fake / "boxhome" / "assets"
    assert [p.name for p in assets.iterdir() if len(p.name) == 16] == [ah]  # one set on the box: the add-time one
    assert (assets / ah / "web" / "assets" / "two.json").read_text() == "two" * 500
    assert not (assets / ah / "web" / "assets" / "new.json").exists()
