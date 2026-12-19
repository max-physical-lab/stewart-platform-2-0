"""The planned G474 reset settles the plate first (home, released, at rest) and never depends on it (#938): tools/fw-flash.sh against stand-ins for uv (the hub's answer),
launchctl, pgrep and the flasher; and host/session/settle.py against a fake session."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

from host.base.linkvocab import LinkError
from host.cal.calstore import CalStore
from host.session import settle
from tests.livestub import live_stub

ROOT = Path(__file__).resolve().parents[1]


def _stub(d: Path, name: str, body: str) -> None:
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


FW_SEED = "0xA4D43B18"  # the calibration's meta.fw before a flash (the old pin)


def _run(
    tmp_path: Path,
    settle_answer: str,
    flasher_rc: int = 0,
    loaded: bool = True,
    power: str = "off",
    bootstrap_rc: int = 0,
    fault: str = "null",
    bootout_rc: int = 0,
    pgrep_rc: int = 1,
    fw_id: str | None = "0x9902286B",  # the image's `<image>.fw_id` (extra.py's file); None: no such file
    name: str = "fw.bin",  # the image's file name (two images may share a directory: each has its own sidecar)
    content: bytes = b"\0",  # the image's bytes; the sidecar's sha256 is of these
    sha: str | None = None,  # a sidecar's sha256 other than the image's (a stale sidecar): None = the image's own
):
    bindir, log = tmp_path / "bin", tmp_path / "calls.log"
    bindir.mkdir(exist_ok=True)
    real_uv = shutil.which("uv")
    # uv: `fw settle` answers what the test says (a non-zero exit with no words: no hub), `status` says the machine is up; the pin is the real module
    _stub(
        bindir,
        "uv",
        f'echo "uv $*" >> {log}\ncase "$*" in *fwpin*) exec {real_uv} "$@" ;; *"fw settle"*) {settle_answer} ;; *"move --target home"*) echo \'{{"ok": true}}\' ;; '
        f'*status*--full*) echo \'{{"motor": "on", "fault": {fault}, "power": "{power}"}}\' ;; '
        f'*status*) echo \'{{"state": {{"power": "{power}", "mode": "idle"}}}}\' ;; esac\n',  # (the client's answer is the brief one: motor and fault only with --full, #996)
    )
    _stub(
        bindir,
        "launchctl",
        f'echo "launchctl $*" >> {log}\n[ "$1" != bootout ] || exit {bootout_rc}\n[ "$1" != bootstrap ] || exit {bootstrap_rc}\n[ "$1" != print ] || {"exit 0" if loaded else "exit 1"}\n',
    )
    _stub(bindir, "pgrep", f"exit {pgrep_rc}\n")
    _stub(bindir, "sleep", '[ "$1" = 0.5 ] && exit 0\nexec /bin/sleep "$@"\n')
    flasher = tmp_path / "flasher.sh"
    flasher.write_text(f'echo "flash $(basename $1)" >> {log}\nexit {flasher_rc}\n')
    img = tmp_path / "img" / name
    img.parent.mkdir(exist_ok=True)
    img.write_bytes(content)
    if fw_id is not None:
        digest = sha or hashlib.sha256(content).hexdigest()
        (img.parent / (name + ".fw_id")).write_text(f"{fw_id} {digest}\n")
    cal = tmp_path / "state" / "calibration.json"
    if not cal.exists():  # (a second image in the same state keeps the calibration the first one pinned)
        CalStore(cal).update("bringup:test", "seed", lambda d: d.update({"meta": {"fw": FW_SEED}}), create=True)
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "SP2_FLASHER": str(flasher),
        "SP2_FLASH_POLL": "0",
        "HOME": str(tmp_path),
        "SP2_STATE_DIR": str(tmp_path / "state"),
        "SP2_CALIBRATION": str(cal),
    }
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh"), str(img)],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        timeout=60,
        check=False,
    )
    return p, log.read_text().splitlines() if log.exists() else []


def test_stop_failures_refuse_flash_and_preserve_pending(tmp_path):
    for loaded, bootout, grep in ((True, 5, 1), (True, 0, 0), (False, 0, 0), (True, 0, 2), (False, 0, 2)):
        case = tmp_path / f"{loaded}-{bootout}-{grep}"
        pending = case / "state" / "fw-flash" / "pending"
        pending.parent.mkdir(parents=True)
        pending.write_text("old-image\n")
        p, calls = _run(case, "exit 1", loaded=loaded, bootout_rc=bootout, pgrep_rc=grep)
        assert p.returncode != 0 and not any(c.startswith("flash ") or "fwpin" in c for c in calls), (p.stdout, calls)
        assert pending.read_text() == "old-image\n"


def test_failed_stop_keeps_recovery_note_and_retry_starts_hub(tmp_path):
    p, calls = _run(tmp_path, "exit 1", bootout_rc=5)
    pending = tmp_path / "state" / "fw-flash" / "pending"
    assert p.returncode != 0 and pending.read_text().strip().endswith("fw.bin")
    assert not any(c.startswith("flash ") or "fwpin" in c for c in calls)
    p, calls = _run(tmp_path, "exit 1", loaded=False)
    assert p.returncode == 0 and not pending.exists()
    assert _kinds(calls)[-2:] == ["flash", "bootstrap"]


def test_drives_on_go_home_before_the_settle(tmp_path):
    (tmp_path / "on").mkdir()
    p, calls = _run(tmp_path / "on", "echo '{\"settled\": true}'", power="on")
    asked = [c for c in calls if c.startswith("uv") and ("move" in c or "settle" in c) and "fwpin" not in c]
    assert "moved home" in p.stdout and [("move" in a) for a in asked] == [True, False]


def test_drives_off_are_not_moved(tmp_path):
    (tmp_path / "off").mkdir()
    p, calls = _run(tmp_path / "off", "echo '{\"settled\": true}'", power="off")
    assert "moved home" not in p.stdout and not any(
        "move" in c and "fwpin" not in c for c in calls if c.startswith("uv")
    )


def _kinds(calls: list[str]) -> list[str]:
    """The calls that matter, in order: the hub's stop, the flash, the hub's start."""
    return [
        c.split()[1] if c.startswith("launchctl") else "flash"
        for c in calls
        if c.startswith("flash") or c.split()[1:2] in (["bootout"], ["bootstrap"])
    ]


def test_no_live_hub_still_flashes_and_says_it_did_not_settle(tmp_path):
    p, calls = _run(tmp_path, "exit 1")
    assert "NOT SETTLED" in p.stdout and "the flash goes on" in p.stdout
    assert "flash fw.bin" in calls and p.returncode == 0


def test_a_hub_that_refuses_is_not_settled_either(tmp_path):
    p, calls = _run(tmp_path, "echo 'Refused: not now'; exit 1")
    assert "NOT SETTLED: Refused: not now" in p.stdout and "flash fw.bin" in calls


def test_a_settled_plate_is_said_and_the_hub_stops_for_the_flash_and_starts_again(tmp_path):
    p, calls = _run(tmp_path, 'echo \'{"settled": true, "after_deg": [1.0]}\'')
    assert p.stdout.startswith("settled:") and "NOT SETTLED" not in p.stdout
    assert _kinds(calls) == ["bootout", "flash", "bootstrap"] and "hub after the flash" in p.stdout
    # #996: the hub's coming up is read from the full status (motor, fault); the brief one has neither, and a loop that cannot match polls all 40 times
    after = [c for c in calls[calls.index("flash fw.bin") :] if c.startswith("uv") and "status" in c]
    assert after == ["uv run --frozen --no-sync python -m host.client --hub real status --full"], after
    assert '"motor": "on"' in p.stdout


def test_a_failed_flash_still_starts_the_hub_and_keeps_its_exit_status(tmp_path):
    p, calls = _run(tmp_path, "exit 1", flasher_rc=3)
    assert p.returncode == 3 and _kinds(calls) == ["bootout", "flash", "bootstrap"]


def test_a_hub_launchd_will_not_start_again_fails_the_run(tmp_path):
    p, _ = _run(tmp_path, "exit 1", bootstrap_rc=5)
    assert p.returncode == 1 and "did not start again" in p.stdout, p.stdout


def test_a_hub_that_comes_back_unhealthy_fails_the_run(tmp_path):
    p, _ = _run(tmp_path, "exit 1", fault='"link lost"')
    assert p.returncode == 1 and "not healthy" in p.stdout, p.stdout


def test_no_launchd_hub_leaves_launchd_alone(tmp_path):
    p, calls = _run(tmp_path, "exit 1", loaded=False)
    assert _kinds(calls) == ["flash"] and p.returncode == 0


def _meta_fw(tmp_path: Path) -> str:
    return json.loads((tmp_path / "state" / "calibration.json").read_text())["meta"]["fw"]


def test_a_successful_flash_pins_meta_fw_to_the_images_id_before_the_hub_starts(tmp_path):
    p, calls = _run(tmp_path, "exit 1")
    assert p.returncode == 0, p.stdout + p.stderr
    assert _meta_fw(tmp_path) == "0x9902286B"
    cal = CalStore(tmp_path / "state" / "calibration.json")
    assert cal.history()[-1].actor == "bringup:fw-pin"
    pin = [i for i, c in enumerate(calls) if "fwpin" in c]
    assert len(pin) == 1 and _kinds(calls) == ["bootout", "flash", "bootstrap"]
    assert calls.index("flash fw.bin") < pin[0]
    assert pin[0] < next(i for i, c in enumerate(calls) if c.startswith("launchctl bootstrap"))


def test_a_failed_flash_leaves_meta_fw_unchanged(tmp_path):
    p, calls = _run(tmp_path, "exit 1", flasher_rc=3)
    assert p.returncode == 3 and _meta_fw(tmp_path) == FW_SEED
    assert not any("fwpin" in c for c in calls)


def test_an_image_with_no_findable_id_is_refused_before_anything_moves(tmp_path):
    p, calls = _run(tmp_path, "exit 1", fw_id=None)
    assert p.returncode == 2 and "no valid FW_ID" in p.stderr, (p.stdout, p.stderr)
    assert calls == [] and _meta_fw(tmp_path) == FW_SEED


def test_a_stale_sidecar_whose_sha_is_not_the_images_is_refused_before_anything_moves(tmp_path):
    p, calls = _run(tmp_path, "exit 1", sha=hashlib.sha256(b"an older build").hexdigest())
    assert p.returncode == 2 and "no valid FW_ID" in p.stderr, (p.stdout, p.stderr)
    assert calls == [] and _meta_fw(tmp_path) == FW_SEED


def test_two_images_in_one_directory_each_pin_their_own_id(tmp_path):
    p1, _ = _run(tmp_path, "exit 1", name="a.bin", content=b"build A", fw_id="0x9902286B")
    assert p1.returncode == 0 and _meta_fw(tmp_path) == "0x9902286B", p1.stdout + p1.stderr
    p2, _ = _run(tmp_path, "exit 1", name="b.bin", content=b"build B", fw_id="0x12345678")
    assert p2.returncode == 0 and _meta_fw(tmp_path) == "0x12345678", p2.stdout + p2.stderr


class _Keeper:
    def __init__(self, rested: bool):
        self.rested, self.waited = rested, None

    def flush(self, wait_s):
        self.waited = wait_s
        return self.rested


def _live(state: str, keeper, lost: Exception | None = None, drives: tuple = (), q=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6)):
    def status():
        if lost is not None:
            raise lost
        return SimpleNamespace(state=state, drives=drives, q=q)

    return live_stub(session=SimpleNamespace(keeper=keeper, machine=SimpleNamespace(status=status)))


def test_settle_releases_what_holds_waits_for_rest_and_reports_before_and_after():
    k, released = _Keeper(True), []
    got = settle.settle(_live("on", k), lambda: released.append(1), 7.0)
    assert got["settled"] and got["released"] and got["why"] is None and released == [1] and k.waited == 7.0
    assert got["before_deg"] == got["after_deg"] and len(got["before_deg"]) == 6


def test_the_rest_is_waited_for_only_once_status_leaves_on_after_the_release():
    """#951: STATUS lags the release by a few polls; a flush that began while it still said `on` ended at once (settled false after 0.01 s)."""
    polls, seen = [0], []

    class _K:
        def flush(self, wait_s):
            seen.append(polls[0])
            return True

    def status():
        polls[0] += 1
        return SimpleNamespace(state="on" if polls[0] <= 4 else "off", drives=(), q=[0.0] * 6)

    live = live_stub(session=SimpleNamespace(keeper=_K(), machine=SimpleNamespace(status=status)))
    got = settle.settle(live, lambda: None)
    assert got["settled"] and got["released"] and seen and seen[0] > 4, seen  # flushed after STATUS read `off`


def test_settle_does_not_release_drives_that_are_already_off():
    released = []
    got = settle.settle(_live("off", _Keeper(True)), lambda: released.append(1))
    assert got["settled"] and not got["released"] and not released


def test_a_plate_still_moving_is_not_settled_and_says_why():
    got = settle.settle(_live("fault", _Keeper(False)), lambda: None)
    assert not got["settled"] and "not at rest" in got["why"]


def test_no_keeper_and_a_lost_link_are_answers_not_errors():
    assert not settle.settle(_live("on", None), lambda: None)["settled"]
    got = settle.settle(_live("on", _Keeper(True), lost=LinkError("link lost")), lambda: None)
    assert not got["settled"] and "link lost" in got["why"]


def test_booting_with_no_drive_on_is_not_released_and_no_encoder_read_says_so():
    """2026-12-14 REAL flash (#1116): the machine was booting with the drives unpowered (every angle NaN); `fw settle` asked for a release, which was Refused while the wait holds legs."""
    released = []
    got = settle.settle(
        _live("booting", _Keeper(False), drives=("off",) * 6, q=[float("nan")] * 6), lambda: released.append(1)
    )
    assert not released and not got["released"] and not got["settled"] and "no encoder read" in got["why"]


def test_booting_with_a_drive_on_is_released():
    released = []
    got = settle.settle(_live("booting", _Keeper(True), drives=("on",) + ("off",) * 5), lambda: released.append(1))
    assert released == [1] and got["settled"]
