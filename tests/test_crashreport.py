"""deploy/crashreport.sh and the launchd wrapper's crash path (deploy/sp2-host.sh; issue #154). A fake `gh` on PATH records every call and
answers the way the calls are used (a view says OPEN; a create hands out #9); the issue of a signature is the one recorded locally when it was
opened (<state>/crashes/issues.tsv), never a search; no test touches GitHub or the real repo
(CRASH_REPO points at a fake name). The wrapper's shims are the tests' own (deploy shims: tests/test_deploy_scripts.py style)."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.deploy_harness import shims

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
CRASH = DEPLOY / "crashreport.sh"
FATAL = '{{"ts": "2026-12-03T10:00:00.000+00:00", "level": "CRITICAL", "event": "fatal", "logger": "host.served.reallive", "msg": "fatal: {msg}"}}'

GH = """#!/bin/sh
echo "gh $*" >> "$FAKE_CALLS"
[ "$FAKE_GH_MODE" = offline ] && exit 1
case "$1 $2" in
  "repo view") exit 0 ;;
  "issue view") echo OPEN; exit 0 ;;
  "issue create") echo "https://github.com/fake/crash-repo/issues/9"; exit 0 ;;
  "issue comment") exit 0 ;;
  "label create") exit 0 ;;
esac
exit 2
"""


@pytest.fixture
def world(tmp_path):
    """A state dir with the real service's error log (one fatal line), a fake gh first on PATH, and the calls it records."""
    state = tmp_path / "state"
    (state / "logs").mkdir(parents=True)
    (state / "logs" / "real.err.log").write_text(
        "boot line\n" + FATAL.format(msg="the motor 1 stalled at 12.5 mm") + "\nlast line\n"
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(GH)
    gh.chmod(0o755)
    calls = tmp_path / "calls"
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "FAKE_CALLS": str(calls),
        "CRASH_REPO": "fake/crash-repo",
    }
    env.pop("FAKE_GH_MODE", None)
    return {"state": state, "env": env, "calls": calls, "tmp": tmp_path}


def report(world, status=75):
    env = world["env"]
    return subprocess.run(
        ["sh", str(CRASH), "real", str(status), str(world["state"]), str(world["tmp"])],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def calls(world) -> list[str]:
    return world["calls"].read_text().splitlines() if world["calls"].exists() else []


def reports(world) -> list[Path]:
    return sorted((world["state"] / "crashes").glob("report-*.md"))


def test_the_first_crash_opens_one_issue_with_the_crash_labels(world):
    r = report(world)
    assert r.returncode == 0, r.stderr
    created = [c for c in calls(world) if c.startswith("gh issue create")]
    assert len(created) == 1 and "--label crash" in created[0] and "--label severity:high" in created[0], calls(world)
    assert not [c for c in calls(world) if c.startswith("gh issue comment")]
    text = reports(world)[
        0
    ].read_text()  # the report the issue body is cut from: the fatal line, the signature, the tail
    assert "the motor 1 stalled at 12.5 mm" in text and "crash-signature:" in text and "Last 50 of " in text
    assert "issues/9" in r.stderr


def test_a_repeat_comments_on_the_recorded_issue_and_no_search_is_made(world):
    report(world)  # the 1st crash opens #9 and records it
    for _ in range(9):  # the 10th is the next filing: it finds #9 in the local record
        assert report(world).returncode == 0
    assert [c for c in calls(world) if c.startswith("gh issue comment 9 ")], calls(world)
    assert sum(c.startswith("gh issue create") for c in calls(world)) == 1
    assert not [c for c in calls(world) if c.startswith("gh issue list") or "--search" in c], calls(world)


def test_every_tenth_crash_comments_and_the_others_only_count(world):
    report(world)  # the 1st: opens the issue
    texts = [report(world).stderr for _ in range(9)]  # crashes 2..10 of the window
    assert sum(c.startswith("gh issue create") for c in calls(world)) == 1
    assert sum(c.startswith("gh issue comment 9") for c in calls(world)) == 1, calls(world)  # the 10th
    assert "counted, reported on the 1st and every 10th" in texts[0] and "opened" not in texts[0]


def test_one_signature_whatever_the_numbers_say(world):
    report(world)
    (world["state"] / "logs" / "real.err.log").write_text(FATAL.format(msg="the motor 4 stalled at 99.1 mm") + "\n")
    report(world)
    sigs = {line.split()[1] for line in (world["state"] / "crashes" / "real.crashes").read_text().splitlines()}
    assert len(sigs) == 1, sigs


def test_offline_writes_the_report_to_the_state_dir(world):
    world["env"]["FAKE_GH_MODE"] = "offline"
    r = report(world)
    assert r.returncode == 0, r.stderr
    assert len(reports(world)) == 1 and "the report is" in r.stderr
    assert not [c for c in calls(world) if c.startswith("gh issue create")]


def test_no_gh_on_the_path_writes_the_report(world):
    jq = shutil.which("jq")
    assert jq is not None, (
        "jq is missing: brew install jq (the reporter reads the fatal line with it; the wrapper needs it too)"
    )
    only = world["tmp"] / "onlyjq"
    only.mkdir()
    (only / "jq").symlink_to(jq)
    for d in ("/usr/bin", "/bin"):  # the reporter's other tools, every one but gh (the Linux runner has gh in /usr/bin)
        for entry in os.scandir(d):
            if entry.name != "gh" and not (only / entry.name).exists():
                (only / entry.name).symlink_to(entry.path)
    world["env"]["PATH"] = str(only)
    r = report(world)
    assert r.returncode == 0 and len(reports(world)) == 1, r.stderr
    assert "gh is not on PATH" in r.stderr


# ---- the launchd wrapper (deploy/sp2-host.sh) ----

UP = "echo 'inet 100.118.39.104 netmask 0xffffffff'"


def wrapper_env(world, uv_body: str) -> dict:
    """The wrapper's environment: its state dir and env file, shims for ifconfig and uv (the uv body is the service's exit), the gh fake."""
    (world["state"] / "env").mkdir(exist_ok=True)
    (world["state"] / "env" / "real.env").write_text("SP2_MACHINE=real:/dev/x\nSP2_RIG=crank-level\n")
    path = shims(world["tmp"], ifconfig=UP, uv=uv_body)[
        "PATH"
    ]  # (tmp/bin, beside the gh fake; calls go to the same file)
    return {**world["env"], "PATH": path, "SP2_STATE_DIR": str(world["state"]), "SP2_WAIT_S": "1"}


def test_an_abnormal_exit_is_reported_and_its_status_passed_on(world):
    env = wrapper_env(world, "exit 75")
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 75, r.stderr  # launchd's KeepAlive restarts on it
    assert [c for c in calls(world) if c.startswith("gh issue create")], calls(world)


def test_a_clean_exit_reports_nothing(world):
    env = wrapper_env(world, "exit 0")
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert not reports(world) and not [c for c in calls(world) if c.startswith("gh ")]


def test_a_stop_from_launchd_is_no_crash(world):
    """launchd's SIGTERM reaches the wrapper, which passes it on; the child's status after the stop is no crash."""
    env = wrapper_env(world, "trap 'exit 143' TERM\nwhile :; do sleep 0.1; done")
    p = subprocess.Popen(
        ["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    for _ in range(300):  # wait until the child (the uv shim) has started
        if any("host.server" in c for c in calls(world)):  # (the hub's call, not the launcher's earlier ones)
            break
        time.sleep(0.1)
    assert any("host.server" in c for c in calls(world)), "the child never started"
    p.send_signal(signal.SIGTERM)
    out, err = p.communicate(timeout=60)
    assert p.returncode == 143, err
    assert not reports(world) and not [c for c in calls(world) if c.startswith("gh ")]


# ---- the exit-status contract (docs/entrypoints.md): >128 is a stop by signal, not a crash ----


def test_a_status_above_128_is_a_stop_by_signal_and_not_filed(world):
    r = report(world, status=143)
    assert r.returncode == 0, r.stderr
    assert "stopped by signal TERM (status 143)" in r.stderr, r.stderr
    assert not reports(world) and not [c for c in calls(world) if c.startswith("gh ")]
    assert not (world["state"] / "crashes" / "real.crashes").exists()  # not even counted


@pytest.mark.parametrize("status", [134, 139])  # SIGABRT, SIGSEGV: crash signals, not stop signals
def test_a_crash_signal_status_is_filed_as_a_crash(world, status):
    r = report(world, status=status)
    assert r.returncode == 0, r.stderr
    assert "stopped by signal" not in r.stderr, r.stderr
    assert [c for c in calls(world) if c.startswith("gh issue create")], calls(world)


def test_a_plain_exit_1_is_still_filed_as_a_crash(world):
    r = report(world, status=1)
    assert r.returncode == 0, r.stderr
    assert [c for c in calls(world) if c.startswith("gh issue create")], calls(world)


def test_a_signal_exit_reaching_the_wrapper_is_not_filed(world):
    """A child killed from outside (not a stop from launchd): its status 129 (SIGHUP) reaches the wrapper and is no crash."""
    env = wrapper_env(world, "exit 129")
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 129, r.stderr
    assert "stopped by signal HUP (status 129)" in r.stderr, r.stderr
    assert not reports(world) and not [c for c in calls(world) if c.startswith("gh ")]


# ---- the signature's basis and the public report (#246: aiohttp's access lines are no failure) ----

ACCESS = '100.118.39.104 - - [03/Dec/2026:10:00:01 +0000] "GET /api/state HTTP/1.1" 200 512 "-" "agent"'
EXC_RECORD = r'{"ts": "2026-12-03T10:00:00.000+00:00", "level": "ERROR", "event": "unhandled", "logger": "host.server", "msg": "handler failed", "exc": "Traceback (most recent call last):\n  File \"a.py\", line 1, in f\nValueError: bad value 42"}'
ERROR_RECORD = '{"ts": "2026-12-03T10:00:00.000+00:00", "level": "ERROR", "event": "pump", "logger": "host.link", "msg": "the drive 3 went silent at 40.0 ms"}'


def test_the_basis_is_the_exception_line_never_an_access_line(world):
    (world["state"] / "logs" / "real.err.log").write_text(f"{ACCESS}\n{EXC_RECORD}\n{ACCESS}\n")
    r = report(world)
    assert r.returncode == 0, r.stderr
    assert "the basis with its numbers taken out: `ValueError: bad value #`" in reports(world)[0].read_text()


def test_without_an_exception_the_last_error_record_is_the_basis(world):
    (world["state"] / "logs" / "real.err.log").write_text(f"{ACCESS}\n{ERROR_RECORD}\n{ACCESS}\n")
    r = report(world)
    assert r.returncode == 0, r.stderr
    assert "the basis with its numbers taken out: `the drive # went silent at # ms`" in reports(world)[0].read_text()


def test_with_only_access_lines_the_status_is_the_basis(world):
    (world["state"] / "logs" / "real.err.log").write_text(f"{ACCESS}\n{ACCESS}\n")
    r = report(world, status=75)
    assert r.returncode == 0, r.stderr
    assert "the basis with its numbers taken out: `real exit #`" in reports(world)[0].read_text()


def test_the_home_directory_is_not_published(world):
    home = world["tmp"] / "home" / "someone"
    world["env"]["HOME"] = str(home)
    (world["state"] / "logs" / "real.err.log").write_text(FATAL.format(msg=f"cannot read {home}/cfg.json") + "\n")
    r = report(world)
    assert r.returncode == 0, r.stderr
    text = reports(world)[0].read_text()
    assert str(home) not in text and "~/cfg.json" in text


def test_the_server_keeps_aiohttp_access_log_off(monkeypatch):
    """aiohttp's access log is one INFO line per request: not a failure, and the reporter must not take it for the signature (#246)."""
    from aiohttp import web

    from hwc.serve import lifecycle

    seen: dict = {}

    def run_app(_app, **kw):
        seen.update(kw)
        kw["loop"].close()

    monkeypatch.setattr("hwc.serve.app.run_app", run_app)
    lifecycle.serve_with_signals(web.Application(), "127.0.0.1", 0)  # (what host.server.main serves with)
    assert seen.get("access_log", "unset") is None, seen


# ---- this instance's lines only, and a signal exit's sender (#388, #397, #371: older instances' fatal lines were quoted) ----


def run_record(world, **fields) -> Path:
    """The wrapper's record of the crashed instance (deploy/sp2-host.sh): start=, from=, pid= (each pid its own line), wrapper_kill=."""
    rec = world["state"] / "crashes" / "real.run"
    rec.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{k}={v}" for k, vs in fields.items() for v in (vs if isinstance(vs, list) else [vs])]
    rec.write_text("".join(f"{line}\n" for line in lines))
    return rec


def test_an_earlier_instances_fatal_line_is_not_this_crashs(world):
    log = world["state"] / "logs" / "real.err.log"
    before = log.stat().st_size  # the fixture's log: an earlier instance's fatal line
    with log.open("a") as f:
        f.write(f"{ACCESS}\n")
    run_record(world, start=int(time.time()), **{"from": before})
    r = report(world, status=1)
    text = reports(world)[0].read_text()
    assert "the motor 1 stalled" not in text, text
    assert (
        "(none: this run logged no fatal line)" in text
        and "the basis with its numbers taken out: `real exit #`" in text
    )
    assert "this run's lines (the log from byte" in text and r.returncode == 0


def test_this_instances_fatal_line_is_quoted(world):
    log = world["state"] / "logs" / "real.err.log"
    before = log.stat().st_size
    with log.open("a") as f:
        f.write(FATAL.format(msg="the drive 2 lost its encoder") + "\n")
    run_record(world, start=int(time.time()), **{"from": before})
    report(world, status=1)
    text = reports(world)[0].read_text()
    assert "the drive 2 lost its encoder" in text and "the motor 1 stalled" not in text


def jetsam(world, name: str, pid: int, age_s: float = 0.0) -> Path:
    diag = world["tmp"] / "diag"
    diag.mkdir(exist_ok=True)
    body = {
        "largestProcess": "python3.13",
        "processes": [
            {"pid": 1, "name": "launchd"},
            {"pid": pid, "name": "python3.13", "reason": "vm-compressor-space-shortage"},
        ],
    }
    f = diag / name
    f.write_text('{"bug_type":"298"}\n' + __import__("json").dumps(body, indent=2) + "\n")
    if age_s:
        t = time.time() - age_s
        os.utime(f, (t, t))
    world["env"]["CRASH_DIAG_DIR"] = str(diag)
    return f


def test_a_kill_by_jetsam_is_named_by_the_report_that_names_the_pid(world):
    run_record(world, start=int(time.time()) - 5, **{"from": 0, "pid": [4241, 4242]})
    jetsam(world, "JetsamEvent-2026-12-06-053314.ips", 4242)
    r = report(world, status=137)
    text = reports(world)[0].read_text()
    assert (
        "the basis with its numbers taken out: `real killed by signal KILL: jetsam (vm-compressor-space-shortage)`"
        in text
    ), text
    assert "JetsamEvent-2026-12-06-053314.ips: pid 4242; the largest process: python3.13" in text
    assert "the motor 1 stalled" in text  # the run's own fatal line is still shown, but it is not the basis
    assert r.returncode == 0


def test_a_jetsam_report_from_before_the_run_or_for_another_pid_names_nothing(world):
    log = world["state"] / "logs" / "real.err.log"
    before = log.stat().st_size  # (the fixture's fatal line is an earlier instance's)
    with log.open("a") as f:  # (this run logged only an ERROR record: not why it was killed)
        f.write('{"level": "ERROR", "msg": "reprobe: legs [0]: no reply"}\n')
    run_record(world, start=int(time.time()) - 5, **{"from": before, "pid": 4242})
    jetsam(world, "JetsamEvent-old.ips", 4242, age_s=3600)  # an earlier run's kill: written before this one started
    jetsam(world, "JetsamEvent-other.ips", 999)  # this run's time, someone else's pid
    report(world, status=137)
    assert (
        "the basis with its numbers taken out: `real killed by signal KILL: sender unknown`"
        in reports(world)[0].read_text()
    )


def test_the_wrappers_own_kill_is_named(world):
    run_record(world, start=int(time.time()), **{"from": 0, "pid": 4242, "wrapper_kill": 30})
    report(world, status=137)
    text = reports(world)[0].read_text()
    assert "`real killed by signal KILL: the wrapper`" in text and "it was still running 30 s after the stop" in text


def test_the_wrapper_records_the_instance_and_the_report_skips_older_lines(world):
    log = world["state"] / "logs" / "real.err.log"  # holds an earlier instance's fatal line
    env = wrapper_env(world, f"echo '{FATAL.format(msg='this run broke')}' >> '{log}'\nexit 75")
    r = subprocess.run(["sh", str(DEPLOY / "sp2-host.sh"), "real"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 75, r.stderr
    rec = (world["state"] / "crashes" / "real.run").read_text()
    assert rec.startswith("start=") and "\nfrom=" in rec and "\npid=" in rec, rec
    text = reports(world)[0].read_text()
    assert "this run broke" in text and "the motor 1 stalled" not in text, text


@pytest.mark.parametrize(("status", "name"), [(134, "ABRT"), (139, "SEGV")])
def test_a_fault_signal_is_the_processs_own_end_and_keeps_its_lines_as_the_basis(world, status, name):
    """ABRT and SEGV are raised by the process itself (review r1 of 86a9dcc6): its own lines are the basis, not a sender."""
    report(world, status=status)
    assert "the basis with its numbers taken out: `fatal: the motor # stalled at # mm`" in reports(world)[0].read_text()
    (world["state"] / "logs" / "real.err.log").write_text(
        f"{ACCESS}\n"
    )  # a run that logged nothing: the signal names it
    (world["state"] / "crashes" / "real.crashes").unlink()  # a new window: this crash is reported, not only counted
    for old in reports(world):
        old.unlink()
    report(world, status=status)
    text = reports(world)[0].read_text()
    assert (
        f"the basis with its numbers taken out: `real killed by signal {name}`" in text
        and "Killed by signal KILL" not in text
    )


def test_a_log_cut_during_the_run_is_read_whole(world):
    log = world["state"] / "logs" / "real.err.log"
    run_record(
        world, start=int(time.time()), **{"from": log.stat().st_size + 10_000}
    )  # the log was longer at the start
    log.write_text(FATAL.format(msg="after the cut") + "\n")
    report(world, status=1)
    text = reports(world)[0].read_text()
    assert "after the cut" in text and "cut during this run" in text


def test_a_kill_no_record_names_takes_this_runs_fatal_line_as_its_basis(world):
    """No sender on record and the run declared its end: two such kills with different fatal lines are two issues, not one."""
    run_record(world, start=int(time.time()), **{"from": 0, "pid": 4242})
    report(world, status=137)
    text = reports(world)[0].read_text()
    assert "the basis with its numbers taken out: `fatal: the motor # stalled at # mm`" in text, text
    assert "Killed by signal KILL: no record names the sender." in text


def test_a_status_above_128_that_names_no_signal_is_an_exit_status(world):
    log = world["state"] / "logs" / "real.err.log"
    run_record(world, start=int(time.time()), **{"from": log.stat().st_size})
    report(world, status=200)
    text = reports(world)[0].read_text()
    assert (
        "the basis with its numbers taken out: `real exit #`" in text and "signal" not in text.split("Fatal line")[0]
    ), text


@pytest.mark.parametrize(
    "record", [None, {"start": 1, "pid": 4242}]
)  # no record (a hand run); a record without where the run began
def test_a_kill_without_this_runs_segment_never_takes_a_fatal_line_from_the_log(world, record):
    if record is not None:
        run_record(world, **record)
    report(world, status=137)
    assert (
        "the basis with its numbers taken out: `real killed by signal KILL: sender unknown`"
        in reports(world)[0].read_text()
    )
