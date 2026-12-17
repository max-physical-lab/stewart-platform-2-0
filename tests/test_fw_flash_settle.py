"""The planned G474 reset settles the plate first (home, released, at rest) and never depends on it (#938): tools/fw-flash.sh against stand-ins for uv (the hub's answer),
launchctl, pgrep and the flasher; and host/session/settle.py against a fake session."""

import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

from host.base.linkvocab import LinkError
from host.session import settle
from tests.livestub import live_stub

ROOT = Path(__file__).resolve().parents[1]


def _stub(d: Path, name: str, body: str) -> None:
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


def _run(
    tmp_path: Path,
    settle_answer: str,
    flasher_rc: int = 0,
    loaded: bool = True,
    power: str = "off",
    bootstrap_rc: int = 0,
    fault: str = "null",
):
    bindir, log = tmp_path / "bin", tmp_path / "calls.log"
    bindir.mkdir()
    # uv: `fw settle` answers what the test says (a non-zero exit with no words: no hub), `status` says the machine is up
    _stub(
        bindir,
        "uv",
        f'echo "uv $*" >> {log}\ncase "$*" in *"fw settle"*) {settle_answer} ;; *"move --target home"*) echo \'{{"ok": true}}\' ;; '
        f'*status*--full*) echo \'{{"motor": "on", "fault": {fault}, "power": "{power}"}}\' ;; '
        f'*status*) echo \'{{"state": {{"power": "{power}", "mode": "idle"}}}}\' ;; esac\n',  # (the client's answer is the brief one: motor and fault only with --full, #996)
    )
    _stub(
        bindir,
        "launchctl",
        f'echo "launchctl $*" >> {log}\n[ "$1" != bootstrap ] || exit {bootstrap_rc}\n[ "$1" != print ] || {"exit 0" if loaded else "exit 1"}\n',
    )
    _stub(bindir, "pgrep", "exit 1\n")
    flasher = tmp_path / "flasher.sh"
    flasher.write_text(f'echo "flash $*" >> {log}\nexit {flasher_rc}\n')
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "SP2_FLASHER": str(flasher),
        "SP2_FLASH_POLL": "0",
        "HOME": str(tmp_path),
        "SP2_STATE_DIR": str(tmp_path / "state"),
    }
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh"), "fw.bin"],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        timeout=60,
        check=False,
    )
    return p, log.read_text().splitlines() if log.exists() else []


def test_drives_on_go_home_before_the_settle(tmp_path):
    (tmp_path / "on").mkdir()
    p, calls = _run(tmp_path / "on", "echo '{\"settled\": true}'", power="on")
    asked = [c for c in calls if c.startswith("uv") and ("move" in c or "settle" in c)]
    assert "moved home" in p.stdout and [("move" in a) for a in asked] == [True, False]


def test_drives_off_are_not_moved(tmp_path):
    (tmp_path / "off").mkdir()
    p, calls = _run(tmp_path / "off", "echo '{\"settled\": true}'", power="off")
    assert "moved home" not in p.stdout and not any("move" in c for c in calls if c.startswith("uv"))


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
