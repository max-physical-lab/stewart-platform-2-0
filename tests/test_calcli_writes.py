"""The calibration file's offline writers never replace a rev they did not read: calcli restore takes the rev `status` showed, and
every calibration write (CalStore, under its lock) is refused while another live process holds the serial port (core/owner.py), except
the hub's own and its jobs' (SP2_CAL_HUB); the boardcal lens write is conditioned on the rev read before its fit."""

import json
import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from core import owner, paths
from host.session import machsel
from host.calrun import boardcal as BC
from host.cal import boardstore as BS
from host.tools import calcli
from host.cal import calhist
from host.link import calmodel
from host.cal.calstore import CalStore, Conflict
from host.served import relink as relink_mod
from host.rules.opening import Opening
from host.rules import zeros
from host.served import realbuild
from host.served.reallive import RealLive
from host.served.realsession import Session
from tests.calfixtures import seed_cal

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    """The state dir is temporary, and the calibration the hub reads (SP2_CALIBRATION) is each test's cal JSON: the file the guard covers."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


def _hub_holds_the_port(path, pid: int | None = None) -> None:
    """Another live process (this one's parent, or `pid`) is the hub for `path`: its marker beside the calibration names it."""
    CalStore(path).held_path().write_text(
        json.dumps(
            {
                "pid": os.getppid() if pid is None else pid,
                "label": "host.server real:/dev/x",
                "device": "/dev/x",
                "since": time.time(),
                "token": "t-held-by-another",
                "git": None,
            }
        )
    )


def _with_trim_pending(path) -> None:
    """Adds a pending trim (rev + 1): trim-discard is a no-op without one, so the write it makes is what a refusal must stop."""
    CalStore(path).update("host:trim", "a trim waits", lambda d: d.update(trim_pending={"legs": [0]}))


def test_restore_refuses_a_rev_the_caller_did_not_read(tmp_path, capsys):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    CalStore(path).update(
        "host:rezero", "moved on", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4])
    )  # rev 2, not seen by the operator
    rc = calcli.main(["--path", str(path), "restore", "1", "--by", "agent", "--reason", "back", "--expect-rev", "1"])
    assert rc == 2 and "calibration changed" in capsys.readouterr().err  # Conflict: rev 2 would be replaced unseen
    assert CalStore(path).read()["rev"] == 2 and CalStore(path).read()["turns"] == [0, 1, -2, 0, 0, 4]


def test_restore_at_the_rev_it_read_goes_through(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    CalStore(path).update("host:rezero", "moved on", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))  # rev 2
    assert (
        calcli.main(["--path", str(path), "restore", "1", "--by", "agent", "--reason", "back", "--expect-rev", "2"])
        == 0
    )
    doc = CalStore(path).read()
    assert doc["rev"] == 3 and doc["turns"] == GOOD["turns"]


@pytest.mark.parametrize("change_turns", [False, True])
def test_restore_does_not_reinstate_old_camera_verification(tmp_path, change_turns):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)
    st = CalStore(path)
    st.update(
        "host:zerocheck",
        "camera confirmed",
        lambda d: d.update(zeros=zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=2).to_doc()),
    )
    if change_turns:
        st.update("host:rezero", "turns changed", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))
    st.update(
        "host:zerocheck",
        "later doubt",
        lambda d: d.update(zeros=zeros.Zeros(zeros.DOUBTED, reason="camera found a discrepancy").to_doc()),
    )
    assert calcli.cmd_restore(st, 2, "agent", "restore settings", st.rev()) == 0
    doc = st.read()
    assert doc["turns"] == GOOD["turns"]
    assert zeros.Zeros.from_doc(doc).state == zeros.DOUBTED


def test_every_calcli_write_is_refused_while_a_hub_holds_the_port(tmp_path, capsys):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    _with_trim_pending(path)  # rev 2: each verb below has a write to make
    _hub_holds_the_port(path)
    rig = str(paths.ROOT / "web/assets/rig.json")  # the built rig: restamp takes its geometry
    for argv in (
        ["--rig", rig, "restamp", "--by", "agent"],
        ["restore", "1", "--by", "agent", "--reason", "r", "--expect-rev", "2"],
        ["trim-discard", "--by", "agent"],
    ):
        assert calcli.main(["--path", str(path), *argv]) == 2, argv
    foreign = {**GOOD, "turns": [0, 1, -2, 0, 0, 4]}  # a program without the store rewrote it (no rev)
    path.write_text(json.dumps(foreign), encoding="utf-8")
    assert calcli.main(["--path", str(path), "adopt", "--by", "agent"]) == 2
    err = capsys.readouterr().err
    assert err.count("calibration write refused") == 4 and "the serial port is held by host.server real:/dev/x" in err
    assert (
        json.loads(path.read_text(encoding="utf-8")) == foreign
    )  # adopt did not take the foreign file in: the bytes are untouched
    assert calcli.main(["--path", str(path), "status"]) == 0  # reads stay free


def test_a_dead_owner_note_does_not_block_a_write(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)
    _with_trim_pending(path)
    _hub_holds_the_port(path, pid=2**22 + 7)  # a marker whose hub is gone
    assert calcli.main(["--path", str(path), "trim-discard", "--by", "agent"]) == 0
    assert "trim_pending" not in CalStore(path).read()


def test_adopt_takes_in_the_foreign_file_the_operator_reviewed(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    path.write_text(
        json.dumps({**GOOD, "turns": [0, 1, -2, 0, 0, 4]}), encoding="utf-8"
    )  # a program without the store rewrites it (no rev)
    assert calcli.main(["--path", str(path), "adopt", "--by", "agent"]) == 0
    doc = CalStore(path).read()
    assert doc["rev"] == 2 and doc["turns"] == [0, 1, -2, 0, 0, 4]


def test_adopt_requires_camera_to_verify_foreign_reference(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)
    foreign = {
        **GOOD,
        "turns": [0, 1, -2, 0, 0, 4],
        "zeros": zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=1).to_doc(),
    }
    path.write_text(json.dumps(foreign), encoding="utf-8")
    st = CalStore(path)
    assert calcli.cmd_adopt(st, "agent") == 0
    doc = st.read()
    assert doc["turns"] == foreign["turns"]
    assert zeros.Zeros.from_doc(doc).state == zeros.DOUBTED


def test_adopt_refuses_a_file_that_changed_between_the_review_and_the_adopt(tmp_path, monkeypatch, capsys):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    path.write_text(
        json.dumps({**GOOD, "turns": [0, 1, -2, 0, 0, 4]}), encoding="utf-8"
    )  # the foreign content the operator reviews
    shown = calcli._print_diff

    def review_then_another_write(d: dict) -> None:
        shown(d)  # the operator reads the diff of what the file holds
        path.write_text(
            json.dumps({**GOOD, "turns": [0, 1, -2, 0, 0, 5]}), encoding="utf-8"
        )  # an unseen write lands before the adopt

    monkeypatch.setattr(calcli, "_print_diff", review_then_another_write)
    assert calcli.main(["--path", str(path), "adopt", "--by", "agent"]) == 2
    assert "changed since it was reviewed" in capsys.readouterr().err
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert "rev" not in doc and doc["turns"] == [0, 1, -2, 0, 0, 5]  # the unseen content was not taken in


def test_lens_write_refuses_a_rev_that_moved_during_the_fit(tmp_path):
    store = CalStore(tmp_path / "cal.json", fullsync=False)
    BC.write_lens(store, {"quality": "good"}, "a", "t0", 0)  # rev 1: creates the store
    store.update(
        BS.ACTOR["lens"], "another lens", lambda d: BS.set_lens(d, {"quality": "warn"}, {"status": "done"})
    )  # rev 2
    with pytest.raises(Conflict) as e:
        BC.write_lens(store, {"quality": "good"}, "b", "t1", 1)  # the fit began at rev 1: refused, nothing written
    assert e.value.kind == "rev" and store.read()["rev"] == 2
    BC.write_lens(store, {"quality": "good"}, "b", "t2", 2)  # the rev the fit began at: goes through
    assert store.read()["rev"] == 3 and store.read()["lens"] == {"quality": "good"}


REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")


def _calcli_in_another_process(path, *argv, env: dict | None = None) -> subprocess.CompletedProcess:
    """calcli as an operator's shell runs it: its own process (in this one the note's pid would be its own, which calcli allows)."""
    return subprocess.run(
        [sys.executable, "-m", "host.tools.calcli", "--path", str(path), *argv],
        cwd=paths.ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, **(env or {})},
    )


@pytest.mark.usefixtures("real_start_check_off")
def test_a_calcli_write_during_the_hubs_session_open_is_refused_and_the_claim_is_released(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    _with_trim_pending(path)  # rev 2: the write the operator tries has something to clear
    seen: dict = {}

    def open_refuses(cls, spec, *a, **kw):  # Session.open: the gate has read the calibration, the port is not open yet
        seen["calcli"] = _calcli_in_another_process(path, "trim-discard", "--by", "agent")
        seen["note"] = owner.read()
        raise machsel.MachineRefused("no calibration for this rig")

    claims, real_claim = [], owner.claim

    def counted(device, label, draft=None):
        claims.append(device)
        real_claim(device, label, draft)

    monkeypatch.setattr(Session, "open", classmethod(open_refuses))
    monkeypatch.setattr(owner, "claim", counted)
    monkeypatch.setattr(machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(realbuild, "rig_of", lambda: {})
    monkeypatch.setattr(realbuild.realwarm, "models", lambda rig, rate: None)
    with pytest.raises(machsel.MachineRefused):
        realbuild.build(machsel.MachineSpec("real", None, "D6B0C1"), Opening(), lambda m: None, None)
    assert (
        seen["calcli"].returncode == 2 and "held by host.server" in seen["calcli"].stderr
    )  # refused while the hub's claim stood
    assert seen["note"] is not None and seen["note"]["pid"] == os.getpid()  # the hub's own claim, taken before the open
    assert claims == ["/dev/cu.usbmodem9"]  # claimed once, before the open
    assert owner.read() is None  # the failed open let the port go
    assert (
        _calcli_in_another_process(path, "trim-discard", "--by", "agent").returncode == 0
    )  # the write is allowed again


def test_the_relink_claims_before_each_open_and_releases_a_refused_try(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    _with_trim_pending(path)  # rev 2
    fresh = SimpleNamespace(
        log=SimpleNamespace(add=lambda *a, **k: None),
        host=None,
        machine=SimpleNamespace(),
        close=lambda stop=True: None,
    )
    refused: list = []

    def open_then_ready(cls, spec, *a, **kw):  # the first try is refused, the second opens
        refused.append(_calcli_in_another_process(path, "trim-discard", "--by", "agent").returncode)
        if len(refused) == 1:
            raise machsel.MachineRefused("the G474 is not ready")
        return fresh

    claims, releases = [], []
    real_claim, real_release = owner.claim, owner.release
    monkeypatch.setattr(
        owner, "claim", lambda device, label, draft=None: (claims.append(device), real_claim(device, label, draft))
    )
    monkeypatch.setattr(owner, "release", lambda token=None: (releases.append(1), real_release(token)))
    monkeypatch.setattr(Session, "open", classmethod(open_then_ready))
    monkeypatch.setattr(machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(relink_mod, "LOOK", 0.01)
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, label="idle": None)  # (the fake session has no runner)
    live = RealLive(
        Session.absent("no USB device with serial 'D6B0C1' is plugged in"),
        machsel.parse("real:sn:D6B0C1"),
        {},
        lambda m: None,
        None,
        1.0,
    )
    try:
        relink_mod.Relink(live, live.spec).run()
        assert refused == [2, 2]  # refused during both opens: the claim stood then
        assert claims == ["/dev/cu.usbmodem9", "/dev/cu.usbmodem9"]  # one claim per try, none leaked
        assert releases == [1]  # the refused try let go; the adopted session keeps the note
        assert live.session is fresh and live.spec.device == "/dev/cu.usbmodem9"
    finally:
        if live.port.serial_token is not None:
            CalStore(path).release_serial(live.port.serial_token)


def test_a_store_opened_before_the_claim_is_refused_by_a_later_write(tmp_path):
    """Sequential, no threads: a store is opened, the hub claims the port, then the store's write runs. The check runs at the write, so
    the write is refused and nothing lands."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    store = CalStore(path)
    _hub_holds_the_port(path)
    with pytest.raises(Conflict) as e:
        store.update("host:rezero", "late", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))
    assert e.value.kind == "held"
    assert CalStore(path).read()["rev"] == 1 and CalStore(path).read()["turns"] == GOOD["turns"]


def test_a_write_holding_the_lock_lands_before_the_hub_claim(tmp_path):
    """Real threads: a write is inside the store's lock when the hub's claim starts. The claim waits for the lock (no note while the write
    runs), the write lands (it passed the owner check before any note existed), and only then does the claim take the port."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    in_write, let_go = threading.Event(), threading.Event()
    errors: list = []
    claimed: list = []

    def slow_write(d: dict) -> None:
        in_write.set()
        let_go.wait(5)
        d.update(turns=[0, 1, -2, 0, 0, 4])

    def writer() -> None:
        try:
            CalStore(path).update("host:rezero", "the write under way", slow_write)
        except BaseException as e:  # (checked by the asserts)
            errors.append(e)

    tokens: list = []

    def hub() -> None:
        try:
            tokens.append(CalStore(path, lock_timeout=5).claim_serial("/dev/x", "host.server real:/dev/x"))
            claimed.append(owner.read())
        except BaseException as e:
            errors.append(e)

    w = threading.Thread(target=writer)
    w.start()
    assert in_write.wait(5)
    h = threading.Thread(target=hub)
    h.start()
    h.join(0.3)
    assert h.is_alive() and owner.read() is None  # the claim is waiting for the lock: no note yet
    let_go.set()
    w.join(5)
    h.join(5)
    try:
        assert not errors and claimed and claimed[0]["pid"] == os.getpid()  # claimed once the write was done
        assert CalStore(path).read()["rev"] == 2 and CalStore(path).read()["turns"] == [
            0,
            1,
            -2,
            0,
            0,
            4,
        ]  # the write landed, not refused
    finally:
        for tok in tokens:
            CalStore(path).release_serial(tok)


def test_the_hub_claim_waits_for_a_write_that_holds_the_lock(tmp_path):
    """A write in progress holds the store's lock: a claim with a short timeout gives up (no note is written), and a claim given time waits
    for the release and then takes the port."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    lock = CalStore(path).lock_path
    with calhist.flock(lock, 1.0, "a write in progress"):
        with pytest.raises(Conflict) as e:
            CalStore(path, lock_timeout=0.05).claim_serial("/dev/x", "host.server real:/dev/x")
    assert e.value.kind == "locked" and owner.read() is None

    holding = threading.Event()
    released: list[float] = []

    def hold() -> None:
        with calhist.flock(lock, 1.0, "a write in progress"):
            holding.set()
            time.sleep(0.4)
            released.append(time.monotonic())  # just before the lock is let go (the with-block's exit)

    t = threading.Thread(target=hold)
    t.start()
    assert holding.wait(5)
    token = None
    try:
        token = CalStore(path, lock_timeout=5).claim_serial("/dev/x", "host.server real:/dev/x")
        returned = time.monotonic()
        assert (
            released and returned >= released[0]
        )  # the claim returned only after the write let the lock go: a wait, not a sleep length
        note = owner.read()
        assert note is not None and note["pid"] == os.getpid()
    finally:
        t.join(5)
        if token is not None:
            CalStore(path).release_serial(token)


def test_the_hubs_own_writes_go_through_while_it_holds_the_port(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    token = CalStore(path).claim_serial(
        "/dev/x", "host.server real:/dev/x"
    )  # this process is the hub: the note's pid is its own
    try:
        CalStore(path).update("host:rezero", "the hub's own", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))
        assert CalStore(path).read()["rev"] == 2
    finally:
        CalStore(path).release_serial(token)


def test_the_fit_writers_are_refused_while_a_hub_holds_the_port(tmp_path):
    """boardcal's lens write and skipwatch's baseline write (the same store call, with skipwatch's actor) go through CalStore's check."""
    store = CalStore(tmp_path / "cal.json", fullsync=False)
    BC.write_lens(store, {"quality": "good"}, "a", "t0", 0)  # rev 1: no hub yet
    _hub_holds_the_port(store.path)
    with pytest.raises(Conflict) as e:
        BC.write_lens(store, {"quality": "warn"}, "b", "t1", 1)
    assert e.value.kind == "held"
    with pytest.raises(Conflict) as e:
        store.update(
            BS.ACTOR["model"], "baseline", lambda d: BS.set_model(d, {"rms_px": 0.1}, {"status": "done"}), expect_rev=1
        )
    assert e.value.kind == "held"
    assert store.read()["rev"] == 1 and store.read()["lens"] == {"quality": "good"}


def test_a_job_the_hub_started_may_write_and_nothing_else_may(tmp_path):
    """SP2_CAL_HUB is the hub's pid (caljobs.Job.start): a job it started writes; another value (not the note's pid) is refused."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    _with_trim_pending(path)  # rev 2
    _hub_holds_the_port(path)  # the note's pid is the parent process
    assert (
        _calcli_in_another_process(path, "trim-discard", "--by", "job", env={"SP2_CAL_HUB": "1"}).returncode == 2
    )  # not the hub
    job = _calcli_in_another_process(path, "trim-discard", "--by", "job", env={"SP2_CAL_HUB": str(os.getppid())})
    assert job.returncode == 0, job.stderr
    assert "trim_pending" not in CalStore(path).read() and CalStore(path).rev() == 3


def test_only_the_file_the_hub_marks_is_guarded(tmp_path):
    """While a hub holds the port: calcli bench writes a temp copy only, and another calibration file (a sim's, an ident run's) has no
    marker and is not the hub's. The marked file is refused (the tests above)."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    _hub_holds_the_port(path)
    assert calcli.main(["--path", str(path), "bench", "-n", "3"]) == 0
    other = tmp_path / "sim" / "calibration.json"
    seed_cal(calmodel.validate(GOOD), other)  # rev 1
    CalStore(other).update("host:trim", "the sim's own", lambda d: d.update(trim_pending={"legs": [0]}))
    assert CalStore(other).rev() == 2
    assert CalStore(path).rev() == 1  # the hub's file was not touched


def test_an_alias_of_the_hubs_calibration_gets_the_same_lock_and_check(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    alias = tmp_path / "alias.json"
    alias.symlink_to(path)
    assert CalStore(alias).path == CalStore(path).path and CalStore(alias).lock_path == CalStore(path).lock_path
    _hub_holds_the_port(path)
    with pytest.raises(Conflict) as e:
        CalStore(alias).update("host:rezero", "through the alias", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))
    assert e.value.kind == "held" and CalStore(path).rev() == 1


def test_the_guard_does_not_depend_on_the_writers_environment(tmp_path):
    """The hub's marker sits beside its file: a writer with no SP2 state variables (an interactive shell on felix), given the file by --path,
    is refused there, and a different file with no marker passes."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    _with_trim_pending(path)  # rev 2
    token = CalStore(path).claim_serial("/dev/x", "host.server real:/dev/x")  # the hub: its marker names this process
    other = tmp_path / "sim" / "calibration.json"
    seed_cal(calmodel.validate(GOOD), other)  # rev 1
    _with_trim_pending(other)  # rev 2
    bare = {k: v for k, v in os.environ.items() if k not in ("SP2_STATE_DIR", "SP2_CALIBRATION")}

    def calcli_trim(p) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "host.tools.calcli", "--path", str(p), "trim-discard", "--by", "agent"],
            cwd=paths.ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            env=bare,
        )

    try:
        refused = calcli_trim(path)
        assert refused.returncode == 2 and "held by host.server real:/dev/x" in refused.stderr
        assert "trim_pending" in CalStore(path).read() and CalStore(path).rev() == 2  # nothing landed on the hub's file
        assert calcli_trim(other).returncode == 0
        assert "trim_pending" not in CalStore(other).read()
    finally:
        CalStore(path).release_serial(token)


def test_fwpin_refuses_live_hub_then_writes_after_release(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)
    store = CalStore(path)
    before = path.read_bytes()

    def history():
        return {p.relative_to(store.history_dir): p.read_bytes() for p in store.history_dir.rglob("*") if p.is_file()}

    original_history = history()
    _hub_holds_the_port(path)
    command = [sys.executable, "-m", "host.cal.fwpin", "0x1234", "firmware.bin"]
    result = subprocess.run(command, cwd=paths.ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 1 and "NOT pinned" in result.stderr
    assert path.read_bytes() == before
    assert history() == original_history
    store.held_path().unlink()
    result = subprocess.run(command, cwd=paths.ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert store.read()["meta"]["fw"] == "0x00001234"
    assert store.read()["rev"] == 2
