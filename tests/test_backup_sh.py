"""deploy/backup.sh: a source file that vanishes after its listing is a skipped file, any other error still fails the run.

The copy is the real rsync (openrsync on macOS) of a temp state dir, throttled (SP2_BACKUP_RSYNC_OPTS=--bwlimit). While it runs, the test
removes from the source every file the drive does not have yet, as the hub's rotation does. openrsync opens a file before the previous
one has finished, so which files still vanish is not fixed in advance: the assertions follow what the copy actually did.
Nothing outside the temp dirs is touched."""

import json
import os
import re
import subprocess
import shutil
import sys
import threading
from pathlib import Path

from tests.deploy_harness import MODES_HOLD

ROOT = Path(__file__).resolve().parent.parent
BACKUP = ROOT / "deploy" / "backup.sh"
ROT = tuple(
    f"rot-{i}.jsonl" for i in range(10)
)  # 100 KB each: at 200 KB/s the copy runs ~5 s, so most are still unopened at the first byte
THROTTLE = "--bwlimit=200"
CLEAN_RUN = [
    "manifest",
    "mirrored",
    "retain",
    "done",
]  # (retain: deploy/ops.json backup.retain has rules; nothing here is old enough to go)


def make_state(
    tmp: Path, names: tuple[str, ...] = (), small: tuple[str, ...] = ()
) -> tuple[Path, Path, dict[str, bytes]]:
    state, dest = tmp / "state", tmp / "drive" / "sp2-state"
    (state / "links").mkdir(parents=True)
    (state / "run").mkdir()
    (state / "calibration.json").write_text('{"zero": 0}\n')
    content = {}
    for n in names:
        content[n] = os.urandom(100_000)
        (state / "links" / n).write_bytes(content[n])
    for n in small:
        content[n] = n.encode()
        (state / "links" / n).write_bytes(content[n])
    (tmp / "drive").mkdir()
    return state, dest, content


def run_backup(tmp: Path, state: Path, dest: Path, rsync_opts: str = "", path: str = "") -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "SP2_STATE_DIR": str(state),
        "SP2_BACKUP_DEST": str(dest),
        "SP2_BACKUP_VOLUME_SENTINEL": "-",  # (the table names the real drive's sentinel: a test copies to a temp folder)
        "SP2_BACKUP_MIRROR_DEST": "-",  # (and a cold mirror: a test never touches the real HDD)
        "SP2_DEPLOY_DIR": str(tmp / "no-deploys"),
        "SP2_BACKUP_RSYNC_OPTS": rsync_opts,
        "PATH": f"{path}{os.environ['PATH']}",
    }
    return subprocess.run([*MODES_HOLD, "bash", str(BACKUP)], env=env, capture_output=True, text=True, timeout=120)


def landed(dest: Path) -> dict[str, int]:
    """Names on the drive, temp names included (openrsync writes .NAME.XXXXXX and renames), with their sizes."""
    out = {}
    for p in dest.rglob("*"):
        try:
            if p.is_file():
                out[p.name] = p.stat().st_size
        except OSError:  # renamed into place while listed
            pass
    return out


def backup_while_rotating(
    tmp: Path, state: Path, dest: Path, names: tuple[str, ...]
) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Runs the backup. At the first byte of any of `names` on the drive, every name not on the drive yet is removed from the source."""
    removed, done = [], threading.Event()

    def rotate() -> None:
        while not done.is_set():
            files = landed(dest)
            if any(n in f and size > 0 for f, size in files.items() for n in names):
                for n in names:
                    if not any(n in f for f in files):
                        (state / "links" / n).unlink()
                        removed.append(n)
                return
            done.wait(0.002)

    t = threading.Thread(target=rotate, daemon=True)
    t.start()
    try:
        r = run_backup(tmp, state, dest, rsync_opts=THROTTLE)
    finally:
        done.set()
        t.join()
    return r, removed


def real_hasher() -> str:
    """The platform's own sha256 command, named by path: the shim sits first on PATH and must exec the real one (macOS: shasum -a 256)."""
    if sys.platform == "darwin":
        return f"{shutil.which('shasum')} -a 256"
    real = shutil.which("sha256sum")
    assert real is not None, "no sha256sum on this host"
    return real


def read_log(state: Path) -> list[dict]:
    return [json.loads(line) for line in (state / "backup.log").read_text().splitlines()]


def test_a_clean_run_mirrors_everything(tmp_path):
    state, dest, _ = make_state(tmp_path, small=("a.jsonl", "b.jsonl"))
    r = run_backup(tmp_path, state, dest)
    assert r.returncode == 0, r.stdout + r.stderr
    log = read_log(state)
    assert [e["step"] for e in log] == CLEAN_RUN
    assert log[1]["msg"] == f"{state} -> {dest}"
    assert (dest / "links" / "b.jsonl").read_text() == "b.jsonl"
    assert (dest / "MANIFEST.sha256").read_text() == (state / "MANIFEST.sha256").read_text()


def test_a_source_removed_after_the_listing_is_skipped_at_hashing(tmp_path):
    """The hash of `doomed` finds it gone (a sha256sum shim removes it, as a rotation between the find and the hash would)."""
    state, dest, _ = make_state(tmp_path, small=("doomed.jsonl", "kept.jsonl"))
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "sha256sum").write_text(
        f'#!/bin/sh\nfor f; do :; done\ncase "$f" in *doomed.jsonl) rm -f "$f"; echo "sha256sum: $f: No such file or directory" >&2; exit 1;; esac\nexec {real_hasher()} "$@"\n'
    )
    (shim / "sha256sum").chmod(0o755)
    r = run_backup(tmp_path, state, dest, path=f"{shim}:")
    assert r.returncode == 0, r.stdout + r.stderr
    log = read_log(state)
    assert [e["step"] for e in log] == CLEAN_RUN
    assert "1 vanished before hashing" in log[0]["msg"]
    manifest = (state / "MANIFEST.sha256").read_text()
    assert (
        "doomed.jsonl" not in manifest and "kept.jsonl" in manifest and not (dest / "links" / "doomed.jsonl").exists()
    )


def test_sources_removed_mid_copy_are_skipped_and_their_manifest_lines_go(tmp_path):
    state, dest, content = make_state(tmp_path, names=ROT)
    r, removed = backup_while_rotating(tmp_path, state, dest, ROT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert removed, "the copy never started: nothing was tested"
    on_drive = {n for n in ROT if (dest / "links" / n).is_file()}
    missing = sorted(set(ROT) - on_drive)
    assert missing and set(missing) <= set(removed), (
        "every removed file was copied before its removal: no vanish was exercised"
    )
    for n in on_drive:  # what the drive has is what the source had
        assert (dest / "links" / n).read_bytes() == content[n]
    log = read_log(state)
    assert [e["step"] for e in log] == CLEAN_RUN
    assert f"{len(missing)} file(s) vanished during the copy" in log[1]["msg"]
    assert sorted((state / "run" / "backup.vanished").read_text().split()) == sorted(f"links/{n}" for n in missing)
    manifest_paths = {line.split("  ", 1)[1] for line in (state / "MANIFEST.sha256").read_text().splitlines()}
    assert manifest_paths == {"calibration.json"} | {
        f"links/{n}" for n in on_drive
    }  # no line for a file the drive lacks
    assert (dest / "MANIFEST.sha256").read_text() == (state / "MANIFEST.sha256").read_text()


def owner_access(root: Path) -> list[str]:
    """Give the owner back every entry under `root` a test chmodded away, the copies rsync made with the source's mode included
    (a mode-000 dir in a basetemp stops pytest from ever removing old basetemps: issue #332); returns what still lacked it."""
    for d, dirs, files in os.walk(root):
        for n in dirs + files:
            os.chmod(os.path.join(d, n), 0o755 if n in dirs else 0o644, follow_symlinks=False)
    return [
        str(Path(d) / n)
        for d, dirs, files in os.walk(root)
        for n in dirs + files
        if not os.access(Path(d) / n, os.R_OK)
    ]


def test_another_rsync_error_still_fails_even_with_vanished_sources(tmp_path):
    """An unreadable source directory is an rsync error whatever else vanished: the run fails, and says both counts."""
    state, dest, _ = make_state(tmp_path, names=ROT)
    (state / "locked").mkdir()
    (state / "locked" / "keep.txt").write_text("keep")
    (state / "locked").chmod(0o000)
    try:
        r, removed = backup_while_rotating(tmp_path, state, dest, ROT)
    finally:
        (state / "locked").chmod(0o755)  # first the source, so the walk below can enter it
        assert not owner_access(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert removed, "the copy never started: nothing was tested"
    last = read_log(state)[-1]
    assert last["step"] == "failed" and re.fullmatch(
        r"rsync exited \d+: [1-9]\d* vanished source\(s\), [1-9]\d* other error line\(s\), \d+ EINTR, \d+ end-of-file",
        last["msg"],
    ), last
    assert "locked" in (state / "run" / "backup.rsync.err").read_text()


def test_an_unreadable_source_fails_the_manifest(tmp_path):
    state, dest, _ = make_state(tmp_path, small=("locked.jsonl",))
    (state / "links" / "locked.jsonl").chmod(0o000)
    try:
        r = run_backup(tmp_path, state, dest)
    finally:
        assert not owner_access(tmp_path)
    last = read_log(state)[-1]
    assert r.returncode == 1 and last["step"] == "failed" and last["msg"] == "the manifest", r.stdout + r.stderr
    assert "cannot hash links/locked.jsonl" in r.stderr


def test_a_quote_or_backslash_in_a_path_keeps_the_log_line_valid_json(tmp_path):
    """The skipped note names the unmounted drive; a quote and a backslash in that path must not break backup.log's JSON."""
    state, _, _ = make_state(tmp_path)
    dest = tmp_path / 'not "mounted" \\drive' / "sp2-state"  # its parent does not exist: the run is skipped (exit 3)
    r = run_backup(tmp_path, state, dest)
    assert r.returncode == 3, r.stdout + r.stderr
    last = read_log(state)[-1]
    assert last["step"] == "skipped" and last["msg"] == f"{dest.parent} is not mounted", last
    assert isinstance(last["elapsed_s"], int)


def test_closed_raw_link_records_leave_the_state_dir_only_once_their_drive_copy_hashes_right(tmp_path):
    """#349: an old raw record whose drive copy matches the manifest goes locally (its hash line kept in RETAINED.sha256); a fresh
    one stays, and so does an old one whose drive copy is wrong. The drive keeps every record."""
    state, dest, content = make_state(
        tmp_path, small=("link-a.jsonl.raw.0", "link-b.jsonl.raw.0", "link-c.jsonl.raw.0", "link-a.jsonl")
    )
    old = 1_000_000_000  # 2001
    for n in ("link-a.jsonl.raw.0", "link-c.jsonl.raw.0"):
        os.utime(state / "links" / n, (old, old))
    r = run_backup(tmp_path, state, dest)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (state / "links" / "link-a.jsonl.raw.0").exists()  # old, its copy checked: archived
    assert (state / "links" / "link-b.jsonl.raw.0").exists()  # fresh: kept
    assert (state / "links" / "link-a.jsonl").exists()  # not a raw record
    assert (dest / "links" / "link-a.jsonl.raw.0").read_bytes() == content["link-a.jsonl.raw.0"]
    assert "links/link-a.jsonl.raw.0" in (state / "RETAINED.sha256").read_text()
    assert [e["step"] for e in read_log(state)][-2:] == ["retain", "done"]


def test_an_old_raw_record_whose_drive_copy_differs_stays(tmp_path):
    state, dest, _ = make_state(tmp_path, small=("link-c.jsonl.raw.0",))
    old = 1_000_000_000
    os.utime(state / "links" / "link-c.jsonl.raw.0", (old, old))
    (dest / "links").mkdir(parents=True)
    path = tmp_path / "fakebin"
    path.mkdir()
    (path / "rsync").write_text("#!/bin/sh\nexit 0\n")  # a mirror that copies nothing: the drive has no right copy
    (path / "rsync").chmod(0o755)
    r = run_backup(tmp_path, state, dest, path=f"{path}:")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (state / "links" / "link-c.jsonl.raw.0").exists()
    assert "removed 0 entr" in r.stdout
