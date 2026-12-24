# Review of `move-job`: mutants

Reviewed: `origin/move-job` at `972961dc0` (product `6d9c5f8e1`, tests `972961dc0`), merge base `3071d8a7c`. One lens only: do the tests catch the change breaking? The hostile reading is another session's.

## Verdict: ship after these fixes

**The product code held up. The tests do not yet guard it.** I found no wrong behaviour in the change through this lens. Of 49 wrong versions, 36 were caught and 13 passed every test I ran, 5 of them on a safety path.

Needed before shipping (tests only, no product change):

1. Tests for findings 1 to 4: Stop, Release and the watchdog when the journal is slow or raises.
2. Tests for findings 5 to 7: a job's end with no hold, the real install's refusal, and a park's intent.
3. A fix for acceptance item 2, which fails about 1 run in 6 on correct code (finding 8). `tools/ship.sh` reruns a red file once, so it would mostly pass as "red once, green on its rerun" and now and then refuse the ship.

Findings 9 to 13 can follow later.

Every survivor was shown to be a real change of behaviour: a probe of mine passes on the branch and fails on that mutant. The probes are in the appendix and can be lifted as they are.

## Follow-up: the newer code on `cloud/move-job`

Checked at `4aa5252a1`, 11 commits past what the rest of this report covers. Only the 13 survivors were run again; **the new product code there has had no mutants of its own**.

- **The product still holds.** All 13 probes pass on it.
- **10 of the 13 survivors still pass every test there, the 5 on the safety path among them**: M04, M12, M27, M30, M34, M35, M42, M45, M47, M49. They were run against its two journal test files, the acceptance file and the 14 other test files it touches.
- M13, M24 and M48 are now caught, M13 and M24 by one emulator test only. A finer M48, which writes `done` with the right reason, still passes (M48b).
- Findings 8, 9 and 13 stand: those tests are unchanged.

Tests for the gaps are ready as one commit on top of `4aa5252a1`, `28c6b806e` on `review/move-job-tests`: 14 cases, 5 s, no emulator, no product change. They catch 12 of the 13 survivors and M48b; M24 is the one the emulator test has. The unmodified code passed them 8 times out of 8, and the repo's lint passes. They close findings 1 to 7, 10 and 12.

One more old test fails under load, on `main`'s code as well: `test_through_the_hub_a_doubted_machine_ends_at_home_and_trusted` in `tests/test_recalibrate.py` takes 3 or 4 camera looks where it wants 2. 2 of 9 runs on the base commit, 3 of 9 on `cloud/move-job` (a further run there failed on the emulator's clock). This change is not the cause.

## Findings, most severe first

Line numbers are those of `972961dc0`.

### Safety path, no test

**1. No test fails if the hold starts waiting for the disk under the runner's lock (M45).** `host/served/jobs.py:232` `ended`, called from `host/served/realhold.py:54`.
- Sequence: a Move runs, the disk stops answering, a Stop comes. If `ended` waits for its row, the hold keeps the runner's lock until the disk answers.
- Effect, measured on the mutant: the Stop still stopped the motion (0.24 s), but a Release sent after it had not gone through 20 s later. The contract says Stop and Release work whatever the journal's state.
- The branch is right: with every append blocked, Stop took 0.06 s and Release 0.02 to 0.81 s in two runs (probe p3).
- `test_a_wedged_disk_...` catches the wider versions (M20, M21), but only through the refused row of an unsaved intent, never through a hold.

**2. No test fails if the intent is waited for under the runner's lock (M47).** `host/served/realmove.py:186`.
- Sequence: a Move is admitted, the disk stalls, a Stop comes during the wait.
- Effect: the runner's lock, which the Stop's hold needs, stays taken until the wait ends: up to 1 s with today's constant. To make it visible p10 stretches the wait to 8 s: on the mutant the lock was still taken 7 s after the Stop, on the branch the Stop was through in 0.04 to 0.08 s.

**3. The bound on the intent's wait is not pinned (M35).** `host/served/jobs.py:42` `INTENT_WAIT_S = 1.0`.
- Sequence: the disk stalls, a Move waits for its intent on the command thread, a Release is queued behind it.
- Effect: with 600 s in place of 1 s every test stays green, and the Release waits that long. The one test of the bound replaces the constant with 0.05. On the branch the Release took 1.01 s (p4).

**4. A journal that raises is contained by two `except` blocks that no test exercises (M34, M49).** `host/served/realhold.py:85` and `:315`.
- M34: an error in `_job_ended` leaves `locked` before `after` runs, so the trial's finish, the recording's save and the park pin are lost (p7).
- M49: an error in `ended_unjudged` kills the watchdog thread, and its guard ends the whole hub (`fatal`) (p8).

### Honest status, no test

**5. A job that ends without a hold: nothing proves its end is written, or written truthfully (M13, M12, M48).** `host/served/realhold.py:89-108` and `:314`.
- M13: remove the watchdog's call to `ended_unjudged`. Every park, and every Move ended by `power release`, then reads `running` until the host restarts. The unit tests call the function directly and never through `watch` (p1, p2).
- M12: skip the pass when the drives are off. Same effect, and a release turns the drives off (p12).
- M48: write `done` without reading the plate. A Move released part way then reads `ended done`. The unit test's plate always stands at the target, so `done` is right there by accident (p1).

**6. A refusal by the real install: nothing proves it stays `not_sent` and names its job (M27).** `host/served/reallive.py:624`.
- Sequence: the intent is saved, then `drive` refuses (a Stop came, or the lease moved on).
- Effect if `placed` is called before the checks: the refusal carries no `job`, and the record says the Move was sent. The unit test replaces `drive` with a stub, so the order inside the real one is unseen (p5, p13).

**7. A park's intent is not tested (M30).** `host/served/realmove.py:183-187`.
- Effect if parks skip the journal: `planned` carries no job, and a park cannot be found later. No test sends `park` and looks at its job (p2).

### Tests that fail on correct code

**8. Acceptance item 2 fails about 1 time in 6.** `tests/test_move_job_emu.py:137`.
- The helper waits for `power_can.enable` to be `None`, sends Enable, and is refused: `enable: the platform is moving`.
- 10 of 56 runs, among them 1 of 10 on the unmodified branch with the machine loaded, 1 of 5 with it quiet, and 2 of 3 on old `main`.
- The cause is older than this branch (see "Outside this change"). The test should ask again on that one refusal.

**9. The first test in `tests/test_move_jobs_emu.py` has two races.** 4 of 48 runs.
- Lines 59-61 read `host.mode` without the runner's lock, then `idle.moved` at once. The hold sets the mode first and `moved` a moment later. Adding 50 ms to the verdict, still under the lock, makes it fail every time.
- Line 77 sends the second Move while the setpoint still settles. It is refused, `the machine moved while it was certified`, and the test then waits 180 s for a `planned` that never comes.

### Smaller gaps

**10. The fsync test counts calls, not bytes (M04).** `host/cal/calhist.py:123-125`. With `flush` after `fsync` the row is still in Python's buffer when the disk is told to sync, so a power cut loses a saved intent. All tests pass, the calibration history's too, which uses the same primitive (p6).

**11. `dropped` is never checked in the journal (M24).** `host/served/jobs.py:239`. It is one of the contract's four outcome words, and a dropped Move can be journaled `short` unnoticed (p9).

**12. The digest may be empty (M42).** `host/served/realmove.py:185`. The test asks only that the key exists (p11).

**13. Acceptance item 4 cannot pass as root on Linux.** `tests/test_move_job_emu.py:223` `unwritable` relies on mode 0444, which root ignores, so the Move is admitted and the failure reads like a broken contract. It passes with that one capability dropped. It should say so, or skip with the reason.

## Mutants

"Unit" is `tests/test_move_jobs.py`. "Emu" is `tests/test_move_jobs_emu.py`. "Item N" is the acceptance test of that number in `tests/test_move_job_emu.py`. Rows marked * are the ones the task named.

- Every mutant met the unit file.
- 31 also met the emulator and acceptance files: all 16 that passed the unit file, and 15 of the others. A dash in the last column means that tier was not run.
- The 14 left after that met 316 existing move, hold, park, Stop, verb and calibration-history tests. One more was caught there (M38).

| Id | The wrong version | Result | Unit test that caught it | Emulator tier |
|---|---|---|---|---|
| M01* | the Go is installed before its intent is saved | caught | intent fsynced before install; unsaved intent refuses; refusal carries its job | emu: journal cannot take the intent; item 4 |
| M02 | the intent is queued, its save not waited for | caught | intent fsynced before install; unsaved intent refuses; wedged disk; earlier start stays unknown; torn last line | – |
| M03* | the journal's append skips the fsync | caught | intent fsynced before install; wedged disk | – |
| M04 | fsync before the row leaves Python's buffer (syncs nothing) | **survived** | none | none |
| M05* | a failed append is ignored (its error dropped) | caught | unsaved intent refuses | emu: journal cannot take the intent; item 4 |
| M06 | an intent not on disk in time counts as saved | caught | wedged disk | – |
| M07* | a Go that left with a swapped-out session is judged on that old session, not `stale` | caught | swapped session is stale | – |
| M08* | the watchdog writes `ended` for a Go still running | caught | watchdog ends a job | emu: found by another page; item 1; item 2; item 3; item 5 |
| M09* | an earlier start's open intent is answered `ended` (stale) | caught | four statuses; earlier start stays unknown | item 3 |
| M10 | the hold writes no outcome on a Stop (the watchdog writes it later, without `stopped`) | caught | hold writes outcome | emu: found by another page; item 2 |
| M11* | the outcome is dropped on a Stop for good | caught | hold writes outcome | emu: found by another page; item 2 |
| M12* | the outcome is dropped when the drives are off (a power release, a park's own release) | **survived** | none | none |
| M13 | the watchdog never looks for Gos that left unjudged (its call removed) | **survived** | none | none |
| M14* | one id for every Move of a start | caught | four statuses; list newest first | item 1; item 2; item 3; item 5 |
| M15* | the id's prefix is the kernel's boot id | caught | four statuses; earlier start stays unknown; torn last line | item 3 |
| M16* | `running` for an earlier start's open intent | caught | four statuses; earlier start stays unknown | item 3 |
| M17* | an unknown id is an empty success | caught | unknown id not_found | – |
| M18 | not_found without how far back the journal goes | caught | unknown id not_found | – |
| M19* | no torn-tail repair | caught | torn last line | – |
| M20* | an end's row is written while the runner's lock is held (waited for) | caught | wedged disk (by the refused row's path only: see finding 1) | – |
| M21 | the hold writes its row itself, on the Stop's thread, under the runner's lock | caught | wedged disk (by the refused row's path only: see finding 1) | – |
| M22* | `done` and `short` swapped in the journal | caught | four statuses; hold writes outcome; watchdog ends a job; rows' fields | – |
| M23 | `stale` and `dropped` swapped in the journal | caught | swapped session is stale | – |
| M24 | a dropped Move is journaled as `short` | **survived** | none | none |
| M25* | `job` needs the lease (its row: free -> lease) | caught | the file does not import: the verb table's own assertion | – |
| M26* | the lookup's handler takes and renews the lease | caught | verb answers its page (by accident: the stub has no such method) | emu: found by another page; item 5 |
| M27 | a Go counts as sent before the install's checks (a refusal there is no longer the job's) | **survived** | none | none |
| M28 | a refusal at the install leaves its job open (no refused row) | caught | refusal carries its job | none |
| M29 | the refusal does not carry its job | caught | refusal carries its job | emu: journal cannot take the intent |
| M30 | a park is not journaled (no intent, no id) | **survived** | none | none |
| M31 | `moved` does not carry the job | caught | hold writes outcome | – |
| M32 | the journal never says `stopped` | caught | hold writes outcome | – |
| M33 | no end pose in the outcome | caught | hold writes outcome | – |
| M34 | a journal that raises in the hold is not contained (the hold's second half is lost) | **survived** | none | none |
| M35 | the intent's wait has no useful bound (600 s): a wedged disk holds the command thread, a Release behind it | **survived** | none | none |
| M36 | a later Move to the same target that ended done fills an earlier start's open intent in | caught | four statuses; earlier start stays unknown | item 3 |
| M37 | after a restart the newest open intent is sent again once the machine is on | caught | none | item 3 |
| M38 | the install does not check the Stop count the Move was admitted under | caught | none | none; caught by the existing `test_real_stop_epoch.py` and `test_real_stop_modes.py` |
| M39 | `job` is refused unless the machine is on | caught | verb answers its page (by accident: the stub has no session) | emu: found by another page; item 4 |
| M40 | a journal that cannot be read fails the lookup | caught | unsaved intent refuses | emu: journal cannot take the intent |
| M41 | a job may end more than once (not closed at its first end) | caught | none | emu: found by another page; item 1; item 2 |
| M42 | the digest is empty | **survived** | none | none |
| M43 | the list is oldest first | caught | torn last line; list newest first | – |
| M44 | an unsaved intent writes no refused row | caught | unsaved intent refuses; wedged disk | – |
| M45* | only the hold's outcome row is waited for, under the runner's lock (a wedged disk then holds a Stop's hold) | **survived** | none | none |
| M46 | `job` needs the lease, consistently (free -> lease, observe off) | caught | the file does not import: the verb table's own assertion | – |
| M47* | the wait for the intent is taken under the runner's lock | **survived** | none | none |
| M48* | the watchdog writes `ended done` for a Go that left unseen, without reading the plate | **survived** | none | none |
| M49 | a failure of the journal's pass is not contained in the watchdog's thread | **survived** | none | none |

Three catches are weaker than they look:

- M26 and M39 are caught in the unit file only because its stub lacks the method the mutant calls. The emulator tier catches both properly.
- M20 and M21 are caught by the refused row, not by a hold (finding 1).
- M28's refused row is watched only through a stubbed `drive` (finding 6).

## Contract to test

"None" means that breaking the promise leaves every test green.

| Promise | Test that fails if it breaks | Mutant |
|---|---|---|
| `planned` carries the job id | intent fsynced before install; emu test 1; item 7 | M30 for a park: **none** |
| `moved` carries the job id | hold writes outcome; items 2 and 7 | M31 |
| A refusal after admission carries the job id | refusal carries its job (stubbed `drive`); emu: journal cannot take the intent | M29; real install's refusal: **none** (M27) |
| Each Move has its own id | four statuses; list newest first; items 1, 2, 3, 5 | M14 |
| The prefix names the host process start, not the kernel's boot | four statuses; earlier start stays unknown; item 3 | M15 |
| All of it is additive | item 7 | not mutated |
| The journal is `jobs.jsonl` in the hub's state directory | items 4 and 6 | not mutated |
| JSON lines with the agreed fields | rows are JSON lines | M33; an empty digest: **none** (M42) |
| Append-only: old rows are never rewritten | **none** compares old rows before and after | not mutated |
| Each row is fsynced | intent fsynced before install | M03; synced before the bytes leave the buffer: **none** (M04) |
| A torn last line is repaired | torn last line | M19 |
| The intent is on disk before the install | intent fsynced before install; unsaved intent refuses | M01, M02 |
| `refused` row for a Move that was not sent | unsaved intent refuses; wedged disk; refusal carries its job | M28, M44 |
| Outcome `done`, `short` | four statuses; hold writes outcome; rows' fields | M22 |
| Outcome `stale` | swapped session is stale | M07, M23 |
| Outcome `dropped` | **none** | M24 |
| `stopped` | hold writes outcome; emu test 1; item 2 | M10, M32 |
| End pose | hold writes outcome | M33 |
| The end is recorded after a Stop | hold writes outcome; emu test 1; item 2 | M11 |
| The end is recorded after a power release or a park's own release | **none** through the real path | M12, M13, M48 |
| No saved intent, no Move, and the reason names the journal | unsaved intent refuses; wedged disk; emu: journal cannot take the intent; item 4 | M05, M06 |
| Stop works when the journal cannot be written | emu: journal cannot take the intent; item 4 | not mutated |
| Stop works when the disk hangs | **none** | M45, M47 |
| Release works whatever the journal's state | **none** | M35, M45 |
| An error raised by the journal does not reach the hold or the watchdog | **none** | M34, M49 |
| Reads work when the journal cannot be read | unsaved intent refuses; emu: journal cannot take the intent | M40 |
| `job` and `job --list` need no lease and take none | a lookup is a free read; emu test 1; item 5 | M25, M26, M46 |
| They answer in every state | driven while on and while stopped only. Released, faulted, booting and no device: **none** | M39 |
| `running`, `ended`, `not_sent`, `unknown` | four statuses | M08, M09, M16 |
| An earlier start's open intent stays `unknown` whatever later Moves do | earlier start stays unknown; item 3 | M09, M16, M36 |
| Unknown id: `ok: false`, `not_found`, how far back the journal goes | unknown id not_found; item 6 | M17, M18 |
| After a restart nothing is sent again, resumed or re-planned | items 3 and 5 (slow tier only) | M37 (caught by item 3) |

## The new tests on main's old code

Run at `3071d8a7c`, the merge base.

- **As they stand, `tests/test_move_jobs.py` and `tests/test_move_jobs_emu.py` cannot be collected there**: `ImportError`, `host.served` has no `jobs`. That proves nothing about single tests, so I ran them again with the new `jobs.py` and `calhist.py` added but not wired in.
- `tests/test_move_jobs.py`, not wired in: 11 failed, 9 passed. The 9 test the journal class alone, so they pass by design. The 11 fail for the expected reasons: the Go has no `job`; it was installed with no intent on disk; the refusal has no `job`; there is no `job` verb row; `moved` has no `job`; there is no `ended_unjudged`; the command line does not know `job`.
- `tests/test_move_jobs_emu.py`, not wired in: both failed. `planned` has no `job`; the Move is not refused.
- Acceptance, on the plain old code:

| Item | Fails on old code because |
|---|---|
| 1, 5, 6 | the command line does not know `job` |
| 2 | the same, in 1 of 3 runs; the other 2 stopped earlier, at the refused Enable of finding 8 |
| 3 | A's `planned` carries no job id |
| 4 | no journal at `jobs.jsonl` after a Move |
| 7 | `planned` carries no `job` |

`tests/test_move_job_control_emu.py`, the harness's own control, passes on old code, as it should.

## How it was run

- Linux container, 4 cores, no jobdesk. Emulator tests did run, with `sp2-daemon` built here from the branch (release) and the published web assets, whose `delivery.json` I had to regenerate.
- The first emulator run timed out on cold caches (no hello within 120 s). Warm, it passed.
- Clean branch: unit 20 passed, emulator 2, acceptance 7, control 1, 25 existing move, hold, park, Stop, verb and calibration files 317, and four node test files 28.
- Everything ran with root's file-permission override dropped, or item 4 fails (finding 13).
- A failure was counted as a catch only when its message fits the mutant. Failures that matched a flake of findings 8 or 9 were run again.

## What I did not check

- **The emulator and acceptance tier for the 18 mutants with a dash.** The unit file had already caught them.
- On the mutants, the 89 s test of `tests/test_write_path_guard.py`. It is static and passed on the clean branch.
- The real machine, macOS, and what fsync means there. Also whether the directory entry of a newly created `jobs.jsonl` survives a power cut: nothing syncs the directory.
- Rust tests: this change touches no Rust. Repo lint.
- The tests on the branch merged with today's `main`, which has moved on by 6 commits. The merge has no conflict and no file in common.
- Two hubs sharing one state directory. An emulated hub started by hand on the real one's directory would write into the same `jobs.jsonl`; other files there carry an `.emu` name.
- Everything the hostile reading covers.

## Outside this change

Not filed, as asked. Both exist on old `main`.

1. **`power_can.enable` says yes, then Enable is refused with `the platform is moving`.** It causes finding 8 and also fails `tests/test_park_fault.py`: 3 of 3 loaded runs on old `main`, 5 of 6 on this branch.
2. **After a power release in the middle of a Move, the frames' `moved` stays empty.** The new journal does record that end; the frames never say it (p1).

## Appendix: the probes

All pass on the branch. Save as `tests/test_zz_probe_jobs.py` and run with `-m 'not timing'`.

| Probe | Fails on |
|---|---|
| p1 | M13, M48 |
| p2 | M13, M30 |
| p3 | M45 |
| p4 | M35 |
| p5 | M27 |
| p6 | M04 |
| p7 | M34 |
| p8 | M49 |
| p9 | M24 |
| p10 | M47 |
| p11 | M42 |
| p12 | M12 |
| p13 | M27 |

```python
"""Reviewer's probes on the unmodified product (not for the branch): what the contract promises and no test of the branch drives."""
import json, threading, time
from host.cal import calhist
from host.cal.calibrate import HOME
from host.served import jobs
from host.session.host import Hold
from tests.realws import emu_server, enable_on, next_msg, run, until
from tests.test_move_jobs_emu import _ask, _move, _page, _sent

Z0 = float(HOME[2])


async def _up(c, hub, live):
    x, me = await _page(c, who="client-x")
    await until(lambda: hub.lease.holder == me)
    await enable_on(x, live, 30)
    return x, me


async def _send(ws, **m):
    await ws.send_str(json.dumps(m))


def _wedge(monkeypatch):
    """The journal's appends block until `gate` is set."""
    gate, real = threading.Event(), calhist.append_log
    monkeypatch.setattr(calhist, "append_log", lambda p, r, **k: (gate.wait(120), real(p, r, **k))[1])
    return gate


def test_p1_release_mid_move_ends_the_job(capsys):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            await _send(x, **_move(Z0 + 8, speed=0.05))
            job = (await next_msg(x, "planned", timeout=90))["job"]
            await until(lambda: live.session.host.mode.label == "move" and not isinstance(live.session.host.mode, Hold), 30)
            await _send(x, type="power", action="release")
            await until(lambda: live.jobs.record(job)["status"] == "ended", 20)
            r = live.jobs.record(job)
            assert (r["outcome"], r["stopped"]) == ("short", False), r
            print("P1", json.dumps({k: r[k] for k in ("status", "outcome", "stopped")}), json.dumps(r["evidence"][-1]))
            print("P1 moved", live.idle.moved)
            await x.close()
    run(go(), 300)
    print(capsys.readouterr().out)


def test_p2_a_park_has_a_job_and_it_ends():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            await _send(x, type="park")
            planned = await next_msg(x, "planned", timeout=90)
            job = planned.get("job")
            assert job, planned
            await until(lambda: live.session.status().state == "off", 120)
            await until(lambda: live.jobs.record(job)["status"] == "ended", 20)
            r = live.jobs.record(job)
            print("P2", json.dumps({k: r[k] for k in ("status", "outcome", "stopped")}), json.dumps(r["evidence"][-1]))
            await x.close()
    run(go(), 300)


def test_p3_a_wedged_disk_during_a_move_stop_and_release_go_through(monkeypatch):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            await _send(x, **_move(Z0 + 8, speed=0.05))
            job = (await next_msg(x, "planned", timeout=90))["job"]
            gate = _wedge(monkeypatch)
            t0 = time.monotonic()
            await _send(x, type="power", action="stop")
            await until(lambda: live.session.status().state == "stopped" and isinstance(live.session.host.mode, Hold), 20)
            t1 = time.monotonic()
            assert t1 - t0 < 5.0, "the Stop's hold waited on the disk"
            r = await _ask(x, {"job": job}, [0])
            print("P3 stop s", round(t1 - t0, 2), "record", r["status"], r.get("outcome"), r.get("stopped"), r["evidence"][-1].get("unsaved"))
            t2 = time.monotonic()
            await _send(x, type="power", action="release")
            await until(lambda: live.session.status().state == "off", 20)
            print("P3 release s", round(time.monotonic() - t2, 2))
            gate.set()
            await x.close()
    run(go(), 300)


def test_p4_a_release_behind_a_move_whose_intent_waits_on_a_wedged_disk(monkeypatch):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            gate = _wedge(monkeypatch)
            sent = _sent(live)
            waiting = threading.Event()
            real = jobs.Journal.intent
            monkeypatch.setattr(jobs.Journal, "intent", lambda self, *a, **k: (waiting.set(), real(self, *a, **k))[1])
            await _send(x, **_move(Z0 + 4))
            await until(waiting.is_set, 60)
            t0 = time.monotonic()
            await _send(x, type="power", action="release")
            refused = await next_msg(x, "refused", re="move", timeout=60)
            await until(lambda: live.session.status().state == "off", 20)
            assert time.monotonic() - t0 < 5.0, "the Release waited behind the intent"
            print("P4 release s", round(time.monotonic() - t0, 2), "refused", refused.get("code"), refused.get("job"), "sent", len(sent))
            assert not sent
            gate.set()
            await x.close()
    run(go(), 300)


def test_p5_a_stop_while_the_intent_waits_voids_the_move(monkeypatch):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            real = calhist.append_log
            slow = threading.Event()
            monkeypatch.setattr(calhist, "append_log", lambda p, r, **k: (slow.set(), time.sleep(0.6), real(p, r, **k))[2])
            sent = _sent(live)
            await _send(x, **_move(Z0 + 4))
            await until(slow.is_set, 60)
            await _send(x, type="power", action="stop")
            refused = await next_msg(x, "refused", re="move", timeout=60)
            r = live.jobs.record(refused["job"])
            print("P5", refused["message"][:120], "|", r["status"], "sent", len(sent))
            assert r["status"] == "not_sent" and not sent
            await x.close()
    run(go(), 300)


def test_p6_the_row_is_in_the_file_when_fsync_is_called(monkeypatch, tmp_path):
    seen, path, fsync = [], tmp_path / "jobs.jsonl", calhist.os.fsync
    monkeypatch.setattr(calhist.os, "fsync", lambda fd: (seen.append(path.read_text()), fsync(fd))[1])
    from tests.test_move_jobs import _intent
    go = _intent(jobs.Journal(path))
    assert go.job in seen[0]


def test_p7_a_journal_that_raises_does_not_break_the_hold(monkeypatch, tmp_path):
    from host.served import realhold
    from tests.test_move_jobs import _running
    go, s, live = _running(tmp_path)
    monkeypatch.setattr(live.jobs, "ended", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("journal")))
    end = realhold.locked(live, None, True, session=s)
    assert isinstance(s.host.mode, Hold) and end[-1]["outcome"] == "done"


def test_p8_a_failing_journal_pass_does_not_end_the_watchdog(monkeypatch):
    from host.served import realhold

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            called = threading.Event()

            def boom(live):
                called.set()
                raise RuntimeError("journal")

            monkeypatch.setattr(realhold, "ended_unjudged", boom)
            await until(called.is_set, 20)
            time.sleep(0.5)
            assert not live.fatal
            await _send(x, type="power", action="stop")
            await until(lambda: live.session.status().state == "stopped", 10)
            await x.close()
    run(go(), 300)


def test_p9_a_dropped_move_is_journaled_dropped_with_its_reason(tmp_path):
    from host.served import realhold
    from tests.test_move_jobs import _running
    go, s, live = _running(tmp_path)
    go.dropped = "the board said no"
    realhold.locked(live, None, False, session=s)
    r = live.jobs.record(go.job)
    assert (r["outcome"], r["evidence"][-1]["why"]) == ("dropped", "the board said no")


def test_p10_a_stop_is_not_held_by_an_intent_waiting_on_the_disk(monkeypatch):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            x, _ = await _up(c, hub, live)
            monkeypatch.setattr(jobs, "INTENT_WAIT_S", 8.0)
            gate, real, slow = threading.Event(), calhist.append_log, threading.Event()
            monkeypatch.setattr(calhist, "append_log", lambda p, r, **k: (slow.set(), gate.wait(60), real(p, r, **k))[2])
            await _send(x, **_move(Z0 + 4))
            await until(slow.is_set, 60)
            t0 = time.monotonic()
            await _send(x, type="power", action="stop")
            await until(lambda: live.session.status().state == "stopped" and live.session.runner.lock.acquire(blocking=False), 7)
            live.session.runner.lock.release()
            print("P10 stop s", round(time.monotonic() - t0, 2))
            assert time.monotonic() - t0 < 4.0
            gate.set()
            await x.close()
    run(go(), 300)


def test_p11_the_digest_tells_two_different_moves_apart(monkeypatch, tmp_path):
    from tests.test_move_jobs import _move as mv, _mover
    live, told = _mover(monkeypatch, tmp_path, lambda page, mode, *a, **k: live.jobs.placed(mode, live.session))
    mv(live, 33.5), setattr(live.session.host, "mode", None), mv(live, 34.5)
    a, b = calhist.read_log(tmp_path / "jobs.jsonl")
    assert a["digest"] and a["digest"] != b["digest"]


def test_p12_a_job_that_left_by_a_release_ends_when_the_power_reads_off(tmp_path):
    from host.served import realhold
    from tests.test_move_jobs import _running
    go, s, live = _running(tmp_path)
    s.host.mode, s.host.power = Hold(s.host.measured(), "idle"), "off"
    realhold.ended_unjudged(live)
    assert live.jobs.record(go.job)["status"] == "ended"


def test_p13_a_move_whose_install_is_refused_by_the_real_drive_names_its_job(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from tests.test_move_jobs import _mover
    live, told = _mover(monkeypatch, tmp_path, None)
    del live.drive  # (the product's own drive)
    real = live.jobs.intent
    monkeypatch.setattr(live.jobs, "intent", lambda *a, **k: (real(*a, **k), setattr(live.lease, "holder", 9))[0])
    live.run_command(1, {"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5})
    refused = [m for m in told if m["type"] == "refused"][-1]
    assert "lease moved on" in refused["message"], refused
    assert live.jobs.record(refused["job"])["status"] == "not_sent"
```
