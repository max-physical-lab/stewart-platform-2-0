DONE

Head of `cloud/suite`: `68dccb4191b55c7ceeb1d096acdf2151a91b74fc`, cut from `main` at `cffc29e08`, now on `main` at `0f6bad84c`.
This file is the only difference between `review/suite-cloudrun` and it. All times are UTC, 2026-12-24.

While I worked, `main` moved on by 309 commits and took 20 of mine. Five remain on the branch:

- `f9998c5f3` `test_run_save_peak`: counts the recorder's own memory, not the whole process's
- `42d722c4c` Recorder: a hand-over between two recordings loses no tick (**product code**)
- `a83b2eafe` `test_session_rec`: the recording no longer ends by itself before the hand-over
- `065d98d12` `docs/workflow.md`: three workers, not four
- `68dccb419` `test_real_emu`: the balance starts once the host knows that the drives are on

## In short

- **The suite gives a verdict here that can be used.** At the head, in a fresh clone set up by one command: 9738 passed, **0 failed**, 7 skipped
  with a reason in words. At the start, 47 failed. Apart from the two tests in the next line, I know of none that is red without a fault.
- **Two unstable tests are left, both with a known cause in product code that I was not to change:** `test_real_emu` (2 red of 36: the daemon
  gets no CPU) and `test_zerocheck` (3 red of 120: the zero's read-back, last but one line here).
- **One real fault was found and repaired:** the recorder lost up to 7 ticks between two recordings.
- **One real fault is left, with a patch:** after setting a zero, the read-back can compare one reading with itself. I recommend the patch below.
- Setting up took 38 to 42 s in the last two fresh clones, the whole suite 55 to 60 min with three workers.

## Tables

Machine: 4 CPUs (x86_64), 16 GB, root, no jobdesk. Python 3.13.18, Node 22.24.0, cargo 1.100.1.

### Baseline: `main` at `cffc29e08`

| Part | Workers | Start – end | Result |
|---|---|---|---|
| Python, no emulator | 4 | 12:11:25 – 12:29:43 | **42 failed**, 7209 passed, 13 skipped |
| Python, emulator files | 2 | 12:29:46 – 13:14:32 | **4 failed**, 1188 passed, 3 skipped |
| Python, `slow` | 3 | 13:14:35 – 13:30:23 | 42 passed, 1 expected failure |
| Rust | 4 | 12:50:22 – 12:53:13 | **1 failed**; cargo stops there, so what follows did not run |
| Node | 4 | 12:48:46 – 12:49:30 | 1354 passed |
| G474 firmware on the host | 1 | 12:49:30 – 12:50:20 | 371 684 checks, 0 failed |
| Lint | – | – | cannot judge `main` itself: without a diff it wants `--all`, which does not finish here (#1908) |

- `tests/test_timeout_order.py` was left out: it stopped at collection, and a bare `pytest` then ran nothing at all.
- Node, G474 and Rust ran beside the emulator files.
- The first `npm run bootstrap` ended with exit 1. The table was measured after I had set the session up by hand: products repaired, history
  complete, `sp2-daemon` built, `zsh` installed at about 12:25. On a session without those steps more is red (see "Setup").

### Head: `68dccb4191b55c7ceeb1d096acdf2151a91b74fc`

| Part | Workers | Start – end | Result |
|---|---|---|---|
| Fresh clone, empty home, `npm run bootstrap` | – | 22:13:27 – 22:14:05 | ready |
| **Whole Python suite**, one command, without `timing` | 3 | 22:14:05 – 23:14:15 | **9738 passed, 0 failed**, 7 skipped, 1 expected failure |
| Rust, complete | 4 | 23:15:32 – 23:19:26 | 521 passed, 0 failed |
| Node | 4 | 23:15:32 – 23:16:23 | 1356 passed |
| G474 firmware on the host | 1 | 23:16:23 – 23:16:28 | 371 793 checks, 0 failed; already compiled |
| Lint, the branch against `main` | – | 22:09 – 22:11 | exit 0 |

The whole run before it, at `f639f5b8d`, had 1 red of 9402: `test_real_emu`, repaired since (`68dccb419`).

## Setup: one command

`npm run bootstrap` now makes a bare Linux cloud session ready (named in `docs/workflow.md`). Before, it stopped with exit 1 here. It now also:

- measures the delivery table again when that alone makes the published products stale (about 3 min);
- builds `sp2-daemon`;
- completes the git history: the session's clone is 50 commits deep, and `tests/test_affected.py` names an older commit;
- installs `zsh`, `rsync`, `zstd` and `net-tools`, which the scripts under test call.

`main` has since made it faster: measured tables are downloaded, and independent steps run side by side. Tried four times in a fresh
`--depth 50` clone with an empty home and those four packages removed: 4 min 22 s, 4 min 7 s, 42 s, and **38 s** at the head.

Then the whole suite, one command: `SP2_NO_JOBDESK='cloud session: no jobdesk' uv run pytest -q -n 3 -m 'not timing'`. **Use three workers on
16 GB:** with four, the kernel killed a worker after 49 min. Three reached 13.0 GB at most.

The command in the brief, `uv run --extra dev pytest`, does not work: the project has no extra `dev`. Plain `uv run pytest` does.

**What bootstrap cannot repair:** a commit whose CAD products have to be built again. It measures small tables only; then it stops and
names the build, which is jobdesk's.

## Failures that were always red here

| Test | Cause (how it was told apart) | Fix | Red when broken on purpose |
|---|---|---|---|
| `test_agentbench_coverage` | the verb `rec.auto` had no place | the same on `main` meanwhile (`ebed35dea`) | the test is this check |
| `test_deploy_scripts` | **`zsh` is needed for a reason**: `deploy/camd.command` is a zsh script (#1254). Only `zsh` hidden: 3 red (this file and `test_deploy_launcher`); back: 0 | bootstrap installs it | – |
| `test_affected` | shallow clone. Same commit: depth 50, 1 red of 21; full history, 0 | bootstrap completes the history | – |
| `test_client_runs` | the session is root, and root may write into a read-only folder | the test has the system refuse the folder, for any user | check removed from `host/client/cli.py`: red |
| `test_delivery_version` | rounding between CPU families: 2.7e-9 and 3.0e-9 against a bound of 1e-9 | bound 1e-8 | servo gain off by 1e-7 reads 1.1e-7; a tick 0.1 ns off reads 3e-3 |
| `test_g474c_app`, `_dsp`, `_scenarios` (19 tests) | no recorded values for x86_64 | recorded; all 21 are bit-equal to the existing Linux ARM ones | – |
| `test_web_scene` | sines differ in the last bit between CPUs (same Node, assets and script under an ARM and an x86 Node) | matrices compared to 1e-9 | a pose moved by 1e-8 mm: red |
| `test_proxies` | a nearly flat cell magnifies a rounding error (points at most 5.3e-15 mm outside) | distance to the hull's planes, 1e-9 mm | piece shrunk by 1e-9, piece missing, cut offset removed: red |
| `test_skip_rules` (5) | its inner file had the name of a real test file, so it failed in every whole run and passed alone (#1910) | inner file renamed | – |
| `test_fw_flash_cut` (1) | needs macOS's `plutil` (#1902) | skipped on Linux with that reason in words | – |
| `test_ship_set`, `test_backup_sh` | root reads files of mode 0 | the scripts run without root's right to pass a file's mode | check removed from `ship-set.sh`: red |
| `test_felix_recover` (2) | a killed job's group lives 1.55 to 1.79 s here until init collects it; the test slept 0.5 s | it waits for the group itself | lost job reported as running: red |
| Rust, `daemon_e2e` raw log | root writes into a read-only folder | the folder is moved away instead | failed rotation kept silent in `rawlog.rs`: red |
| `test_backup_sh`, `test_felix_job`, `test_plat_sh` | `rsync`, `zstd`, `ifconfig` missing | bootstrap installs them | – |
| `test_timeout_order` | as you wrote, repaired elsewhere | left alone; on `main` now (`a2062848c`), in the head runs | – |
| `test_pose_sot` | came with `main` later: a test wrote numbers under the key "home" | repaired on `main` (`478be6cff`) | – |
| `test_lane_place` | came with `main` later: `felix-run.sh` sweeps in the background, and one run's sweep wrote into the next run's call log. 24 of 24 red | repaired on `main` (`31359f33d`) | – |

## Failures that came and went

Counts are red of runs, four processes at once on 4 CPUs. "Busy" adds one process per CPU that only spins. Before = `cffc29e08`. After: the first
five tests at `d54fbeef1`, which is the head before its last rebase, the others at `3df8b35f4` or later. (These, `a9efb5b61`, `69756cd50` and
`f639f5b8d` are earlier states of this branch.)

| Test | Before, quiet | Before, busy | After, quiet | After, busy |
|---|---|---|---|---|
| `test_rtrun_host_died` (dead daemon) | 1 of 12 | 4 of 12 | 0 of 12 | 0 of 12 |
| `test_emu_stall` (stop past the limit) | 4 of 12 | 7 of 12 | 0 of 12 | 0 of 12 |
| `test_park_fault` (3 tests) | not counted | 3 of 36 | 0 of 36 | 0 of 36 |
| `test_real_stream_wall_emu` | 6 of 12 | 5 of 12 | 0 of 12 | 0 of 12 |
| `test_real_emu` (balance, lost uplink) | 1 of 12 | 2 of 12 | **2 of 24** | 0 of 12 |
| `test_session_rec` (powered time) | 4 of 8, cold start | 0 of 12, warm | 0 of 12 | 0 of 12 |
| `test_park_hub` | 3 of 12 | 3 of 12 | 0 of 12 | 0 of 12 |
| `test_playground_emu` | 5 of 12 | 5 of 12 | 0 of 12 | 0 of 12 |
| `test_sense_emu` | not counted | 3 of 24 without the fix | 0 of 12 | 0 of 12 |
| `test_move_verdict` | not counted | not counted | 0 of 12 | 0 of 12 |
| `test_turns_away_from_home_emu` | 6 of 12 | 0 of 12 | 0 of 12 | 0 of 12 |
| `test_stopnote` (replacement session) | not counted | 2 of 160 | 0 of 160 | 0 of 160 |
| `test_zerocheck` (1559) | 3 of 108 | 0 of 12 | not repaired, see "Product code" | |
| `test_real_server` | 0 of 24 | 0 of 24 | not reproduced, not touched | |

Some quiet rounds were not fully quiet: I ran single tests beside them. One round of `test_real_emu` is not counted: my script repeated the
test in a process whose emulator the first pass had ended.

**Cause, fix, proof**

- **`test_rtrun_host_died`**: a killed daemon closes its socket before its exit code can be read, and the hub looked in between. The test
  holds the hub's loop until the exit is known. No assertion changed.
- **`test_emu_stall`**: it measured this computer. It wanted the emulator less than 2.0 wall s behind; it now asks whether the emulator
  caught up at all since it runs again. With the code it guards switched off (`Emulator._forgive`): red, 3 of 3.
  *Not explained:* in 1 of 82 earlier runs, counting my copies of the test, the lost link was noticed after 15.0 s, 11 allowed; 8.4 s is
  normal. It has not come back in 24 runs since `main` changed the clock (`aa77624e4`, `3fe9cc1b5`). I did not raise the bound.
- **`test_park_hub`**: the 3.0 deg allowed for the stop also held the way travelled until the board had the stop, which is this computer's
  speed. That way is now measured and taken off. Red with drives that brake in 0.2 s (4.39 deg) and with a hub that ends without its stop.
- **`test_park_fault`, `test_playground_emu`, `test_move_verdict`, `test_sense_emu`**: the plate rings after its brake, and one frame between
  two swings allows an Enable that the next refuses. They now wait until Enable has been allowed for 0.5 s of simulated time.
- **`test_playground_emu`**, second cause: it sent the next move while the last one's setpoint still crept on, and the hub rightly refused it.
  It now waits until the setpoint stands. One run of an earlier version of this fix, at double load, waited over 600 s; I did not learn on
  what, and it did not come back in the 24 runs above.
- **`test_sense_emu`**, second cause: the hub's own tilt watch borrows the same IMU stream every 7 s or so. It is now off in this test. With a
  `sense` that leaves a stream running: red, 2 of 2.
- **`test_real_emu`**, three causes. (a) The loss is counted at least 10 ms before the machine says "fault", and the test read both at once: it
  now waits for the fault. (b) It started a balance as soon as the machine said "on", before the host had taken that in; this made the only red
  of one whole run. It now uses the session's own wait for that. With that one frame held back for 6 s: old test 3 of 3 red, new one 0 of 3.
  (c) **Still open, the 2 of 24:** the daemon gets no CPU for up to 0.2 s and takes the link for lost, see "Product code", 2. I have the log of
  one of the two; the other counted one lost link too many, which fits, but I did not log it.
- **`test_session_rec`**: in a fresh session the first routine compiles its kernels for about 10 s. The plate stands still meanwhile, and the
  recording ended by itself after 5 s instead of by the hand-over. Cold start: old test red, new one green. It also showed a real fault, see
  "Product code".
- **`test_turns_away_from_home_emu`**, **`test_stopnote`**: each looked before another thread had finished: the motor supply coming back, a Stop's
  token given back. `main` landed the same repairs (`80a90265a`, `7267e6366`), so mine are dropped.
- **`test_real_stream_wall_emu`**: repaired on `main` (`363267c75`, `a5fa34434`). I only counted.
- **`test_run_save_peak`**: it measured the memory of the whole process, other threads included (335 bytes a tick, 300 allowed; 212 alone). It
  now counts what its own calls allocate. With a noisy thread: old test red, new one green. With a recorder that keeps objects: both red.
- **The emulator itself** (`host/emu/process.py`): Linux gives a dead emulator's device name to the next one, so a hub could connect to another
  test's board. Seen in the daemon's log for 1 of 16 hubs, and likely for 3 more. The name now stays taken until the emulator object is closed.
  New test, red on the old code. Checked on Linux only.

## Product code that was wrong

**Repaired here: the recorder lost ticks between two recordings** (`host/served/realrecord.py`, `host/served/realsessionrec.py`). The automatic
recording promises "no tick between" when it rolls on or gives way to another recording. But the old one's end and the new one's start were two
steps, and ticks arrive on a thread of their own. On a busy machine 21 of 72 hand-overs lost 1 to 7 ticks. The hand-over is now one step.
`test_session_rec` saw it only now and then, because it allowed a gap as long as the machine was late. It now counts ticks: with the old code
2404 came and 2403 were kept.

**Gone on `main` meanwhile, probably by `be3582b1d`: a finished move could end past its target.** Earlier today I saw 0.26, 0.36 and 0.63 mm on
the emulator under load. On today's `main`, 36 moves under load all ended on their target.

**Left alone**, because it touches zeros, power, faults or the real-time loop:

1. **After setting the zero, the read-back can compare one reading with itself** (`host/calrun/rezero.py`, `read_after`). It polls every
   10 ms, the reading changes every 20 ms, and "two in a row agree" is then true at once, for an angle from before the zero was set:
   `rezero: legs read 22.5° off after one try: not saved`. It refuses a good zero; I saw no bad one saved. `test_zerocheck` (1559) is red now
   and then because of it (3 of 120). The patch below asks for two different readings: 0 of 60 red. At the head it applies, both test files
   pass with it, and its own test is red without it. **I recommend it**; it needs the review that zero code gets.
2. **A daemon short of CPU loses the link on the emulator** (`STATUS too old to drive`). The simulated clock waits for a slow emulator, not for
   a slow daemon. In the run I logged, the daemon's link thread stood still for 185 ms and took the link for lost 0.6 s after the drives
   came on. It connected again, and the machine stood "stopped". That is safe, but it makes `test_real_emu` red now and then.
3. **`Client.power("enable")`** (`host/client/api.py`) trusts one frame that allows Enable, so an Enable right after a stop can be refused.
4. **A dead daemon is sometimes reported as "closed IPC socket"** instead of with its exit code (`host/rtclient/machine.py`, `reader_failed`).

Patch for 1:

```diff
diff --git a/host/calrun/rezero.py b/host/calrun/rezero.py
index 5bf2a137b..982b1b825 100644
--- a/host/calrun/rezero.py
+++ b/host/calrun/rezero.py
@@ -116,13 +116,14 @@ def read_after(session, sent_after: float, wait: float = FRESH_WAIT) -> np.ndarr
     reply came, so anything later was sent after the ORIGIN applied): fresh samples are taken until two in a row agree within STILL, as
     `still` waits for its samples, so a plant still sagging after the relabel is not judged mid-flight (#1687). A fault, or a state an
     ORIGIN is not taken in, is never returned. ValueError when no fresh sample arrives within `wait` link s, or none settles within
-    STILL_WAIT_S of the first fresh one: nothing is judged from a stale or a still-moving read."""
+    STILL_WAIT_S of the first fresh one: nothing is judged from a stale or a still-moving read. Each sample is a later STATUS than the last:
+    the host's copy changes every 20 ms, and the first one to arrive may have left before the ORIGIN applied."""
     m, clock = session.machine, session.clock
-    end, settled_by, prev = clock.now() + wait, None, None
+    end, settled_by, prev, seen = clock.now() + wait, None, None, sent_after
     while True:
         st = m.status()
-        if st.state in SETTLED and st.now > sent_after:
-            q = st.q.copy()
+        if st.state in SETTLED and st.now > seen:
+            q, seen = st.q.copy(), st.now
             if prev is not None and np.all(np.abs(q - prev) < STILL):
                 return q
             if prev is None:
diff --git a/tests/test_rezero_settle.py b/tests/test_rezero_settle.py
index 2de2eae01..3f91bbaf7 100644
--- a/tests/test_rezero_settle.py
+++ b/tests/test_rezero_settle.py
@@ -1,17 +1,20 @@
-"""The first fresh read after ORIGIN (host/calrun/rezero.py read_after), on the emulated G474 (tests/emufix.py crude_session): a
-plant still sagging after the relabel must not spend a round."""
+"""The first fresh read after ORIGIN (host/calrun/rezero.py read_after): a plant still sagging after the relabel must not spend a round
+(on the emulated G474, tests/emufix.py crude_session), and one STATUS read twice is not two samples."""
 
 import math
 import threading
 from dataclasses import replace
+from types import SimpleNamespace
 
 import numpy as np
 
+from host.base.linkvocab import Status
 from host.cal import calib as C
 from host.calrun import rezero
 from host.cal.calstore import CalStore
 from host.calrun.rezero import TURN
 from tests.emufix import crude_session, wait_booted
+from tests.livestub import resting_machine, session_stub
 
 
 def test_a_sagging_first_fresh_read_after_origin_still_commits_in_one_round(tmp_path, monkeypatch):
@@ -48,3 +51,18 @@ def test_a_sagging_first_fresh_read_after_origin_still_commits_in_one_round(tmp_
         assert C.load(path).rev == 2 and CalStore(path).rev() == 2  # (one round: begin, commit)
     finally:
         s.close()
+
+
+def test_a_status_that_left_before_the_origin_is_never_its_own_second_sample():
+    """The host's STATUS changes every 20 ms and is polled faster. The first one after the ORIGIN's reply may have left before the ORIGIN
+    applied: read twice, it agreed with itself and the old angle was returned."""
+    old, new = np.zeros(6), np.full(6, TURN)
+    t = [1.0]
+
+    def status() -> Status:
+        k = int((t[0] - 1.0) / 0.02 + 1e-9)
+        return Status(np.zeros(6), (old if k <= 1 else new).copy(), state="off", now=1.0 + 0.02 * k)
+
+    clock = SimpleNamespace(now=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
+    s = session_stub(machine=resting_machine(status=status), clock=clock)
+    np.testing.assert_array_equal(rezero.read_after(s, status().now), new)
```

## What cannot run in a cloud session

No test file is left out as a whole. What does not run, or does not count:

- **`timing` tests**, which need a machine to themselves (18): `test_calstore`, `test_caltrim_snapshot`, `test_camd` (2), `test_camd_lazy`,
  `test_emucam_host`, `test_geomjudge` (2), `test_hold_finish_thread`, `test_imu_stream`, `test_readhist_clock`, `test_real_emu` (2),
  `test_realpowerup_emu`, `test_routine_emu`, `test_stallwatch`, `test_stop_hung_camd`, `test_walkbatch`.
- **macOS only:** `test_fw_flash_cut` (1), `test_rawlog_golden` (1), `test_thread_qos` (2), `test_kfkernel` (1).
- **Private data:** `test_vision_detect` (2: clips and saved frames of the real machine).

## Times

| What | Start – end | Workers | Note |
|---|---|---|---|
| Session's machine started | about 12:07 | | 4 CPUs, 16 GB |
| First `npm run bootstrap` | 12:07:56 – 12:08:24 | | exit 1 |
| Environment ready, repaired by hand | 12:11:21 | | |
| Baseline, all parts | 12:11:25 – 13:30:23 | 4 / 2 / 3 | 79 min |
| Whole suite in one command, `a9efb5b61` | 16:33:32 – 17:27:25 | 4 | 53 min 53 s; one worker killed for memory |
| Rust, Node, G474, `69756cd50` less one test line | 17:50:17 – 17:54:05 | – | side by side |
| Whole suite, `69756cd50` | 18:02:34 – 19:17:42 | 3 | 75 min |
| **Whole suite, `f639f5b8d`** | 20:09:11 – 21:03:53 | 3 | **54 min 42 s, the shortest without a killed worker** (52 min of tests, the rest compiling) |
| Rust, Node, G474, `d54fbeef1` | 22:04:31 – 22:07:59 | – | side by side; lint after it, 48 s |
| **Whole suite, the head** | 22:14:05 – 23:14:15 | 3 | 60 min 10 s (57 min 55 s of tests); up to 12.9 GB |
| Rust, Node, G474, the head | 23:15:32 – 23:19:26 | – | side by side |

## What was not checked

- **Nothing on macOS**, and the changes on no other kind of processor. That matters most for the emulator's device names and for the tests
  that now run without root's rights.
- The `timing` tests: a red one does not count here, so I did not judge them.
- `test_zerocheck` was not counted again at the head; the code behind its red is unchanged there.
- `test_real_server`: green in 48 runs, so I could not learn why it fails elsewhere.
- Nothing on the real machine. The recorder's change was tested on the emulator only.
- The hand-over's other streams (the IMU's lines and the camera's) still end and start in two steps. By reading only; nothing promises that
  they are complete.
- Counts are 12 quiet and 12 busy runs unless the table says otherwise. A test that fails less than about once in 10 runs can pass them.

## A mistake of mine

At 17:46 I pushed after a rebase that had stopped half way, and `cloud/suite` held plain `main` for 9 seconds, until I had pushed my commits
again. Nothing was lost, and no other branch was touched.
