DONE: all six issues of `start` are fixed on `cloud/batch-1226-start` (5 commits on train-1225 0cd86b735); lint green; 481 of the 482 reached test files green, the one red (test_lane_place, #1957) is red on the train too

| commit | issue | what holds it now |
|---|---|---|
| 49540b4c1 | #1924 | a first read's rate is NaN (`Reading.first`, `Reading.update`); `powerview.fastest_crank` alone reads it: unknown speed = inf, refused as `moving`; the start check uses the same function |
| 3896b65d7 | #1941, #1944 | each refusal carries its code from where it is decided; `PASSING` (host/base/refused.py) is the one list the idle park asks |
| aa6b8f204 | #1945 | `leasing.watch_hold` cancels the start under way through its Watch (move, script, stream, trial), code `hold_ended` |
| 00cacbb22 | #1864 | the hold keeps its reason on the Go (`Go.cut`); `host.moved` and the job journal read the same `why` |
| 784cfdb34 | #1891 | daemon cause `recovery_held` beside `recovery`; one `hold` row with the reason, ahead of the command; the status names the host |

| check | result |
|---|---|
| `npm run lint` | rc 0 |
| `cloudgreen run cloud/batch-1226-start --shard 1/1 --base origin/train-1225` | on f4928193b: 474 green, 8 red, the same 8 when run again |
| those 8 on the final commit | 7 green (stand-ins with no read time, a helper that read once: fixed in the tests), test_lane_place red as on eef00dd1c (review/run-t1225-reds) |
| `cargo test -p sp2-daemon --lib` | 205 passed |
| planted faults (table below) | 26 of 26 caught (2 escaped at first; a test was added for each) |

Decided
- #1945: the idle park took the cancelled start, still on its way out, for new work and lifted the ran-out pin of #953. A cancelled start is no work any more (`idlepark._in_use`). Without this the fix would have let the machine park by itself after a fault.
- #1945: the next holder's own start is spared; it is known by the hold its leading page names. The hold record is not read under the runner's lock.
- #1944: a slow disk is the new code `journal_late` and is asked again; a disk that refused the row keeps `journal_unsaved` and pins. On the wire a slow save said `journal_unsaved` before; nothing in the repo read it.
- #1941: only the two raises on a Move's or park's way carry the gate's code; a script, a stream or a trial refused at admission still answers in words alone.
- #1924: a leg that does not read hides nothing and blocks nothing, as before; only a leg that reads and has no rate counts as unknown.

Differs from the brief
- The reached tests ran with `--base origin/train-1225` (482 files, this diff's). The command's default base is main, which adds the whole train (858). The final commit differs from the one tested in full (f4928193b) by five test files only; every test file that uses them ran again.
- New issue #1952: a recalibration goes on enabling and moving after its bench hold ended (read from the code; not fixed here).

For the reviewer, faults to plant (all tried here) and the test that catches each
| fault | caught by |
|---|---|
| first read's rate 0 / the runner fills in 0 / a returning leg's rate 0 / `at()` carries NaN | tests/test_reading.py |
| unknown speed ignored / an unread leg blocks too | tests/test_powerview.py |
| the stall or the stale look without its code | tests/test_drive_gate.py |
| admission, install or "another start" drops the code | tests/test_move_save_window.py |
| every refusal passes | tests/test_idlepark.py |
| slow save says unsaved / a full disk passes | tests/test_move_jobs.py |
| start not cancelled / next holder's start cancelled / spared whenever somebody holds / a cancelled start lifts the pin / cancel without code | tests/test_move_save_window.py |
| the certify call uses an answer that came after the cancel | tests/test_certify_watch.py |
| hold's reason not kept | tests/test_move_jobs.py |
| it overwrites the command's own / `moved` without `why` | tests/test_move_end_verdict.py |
| no `hold` row | tests/test_stop_rests.py |
| status names the daemon | tests/test_stopnote.py |
| daemon says `recovery` for a Hold | rt_loop.rs unit test (tried); tests/test_recovery_held_emu.py asks the same of the real daemon |

Not verified, and limits
- Nothing ran on the machine, and the daemon must be rebuilt and deployed with the host for #1891 (an old daemon still says `recovery`).
- When the host itself sees the camera evidence end, its Hold can reach the daemon before the 0.3 s lease runs out (read from the code, not measured); the cause then reads `recovery_held`; the `hold` row says the evidence ended.
- #1891's comment: a recovery stopped by `stopScript` or `mode move` still needs an Enable afterwards. The status now names the host, but the page that pressed gets no message of its own.
- #1864: a Go the runner abandoned before the watchdog's hold (a refused MOTION, a refused trajectory) still leaves `host.moved` at the Move before it; its job record has the reason.
- #1924: whether an Enable can fall into the G474's own first-read gap (`fw_boot.c`) was not looked at.
