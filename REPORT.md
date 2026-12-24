SHIP the four wire commits: no fault in them reaches the machine. But the train cannot land yet: its own lint gate is red on three points (below), one of them fixed here.

Lens `wire`: #1860 `1fd6f50b1`, #1893 `a26462cd7`, #1898 `528f723b7`, #1892 `47cd1dc5d`, read at `9f94b8851`. Fixes and tests: `cloud/train2-wire` (`f52a07144`).

## What stops the train from landing

Seen on `9f94b8851` with nothing of mine on it:

| Gate check | Cause | State |
|---|---|---|
| `test_weaken` | `c4f3c1b3d` adds a `skipif` in `tests/test_move_job_emu.py` and its message has no `Test-removed:` line | open: the message of that commit must be amended, a later commit cannot do it |
| `tests/test_repo_rules.py::test_module_sizes_only_shrink` | `tests/test_recalibrate.py` has 409 statements, limit 400 | open: needs a split, left to its author |
| `tests/test_skip_rules.py` | the same skip declares no `allowed(premise=...)` | fixed, `f52a07144` |

## Faults found

Neither moves the machine; both make an analysis tool wrong. Each has a test that is red without its fix.

| Fault | Shown by | Fix |
|---|---|---|
| `host/shadow/replay.py` applied a later calibration at the row's hub time to raw records on the daemon's time, so it kept the old zeros 0.5 to 2.2 s too long on REAL. It is #1892's cause in a reader that commit did not touch, older than the train | unit test: switch at 409.5 instead of 407.0 | `9d76f7b73` |
| `followfault scan` puts a follow fault already standing when the hub connects under no firmware: the `state` row is written before the `firmware` row | 10 of 10 connects of the real daemon to the fake board | `e2c3dba11` |

## What was run

The daemon is a release build, the board is the tests' fake G474 on a pty.

| Question | Result |
|---|---|
| Host /17, daemon /16 | 12 of 12 opens refused, both versions named, 0 frames decoded |
| Host /16, daemon /17 | 12 of 12 refused, the same |
| Host /17, daemon /17 | 4 of 4 opened, the board's id read |
| Layout | the id is the last u32, little-endian, in both codecs, held by one golden frame. 464, 448, 312 and 476 bytes are refused in Python; 464 and 472 in Rust (new test) |
| Before the first STATUS, link down | id 0 in the frame, `msg` is None, a recording pins null |
| Link lost, same image back | no new row, the same id |
| Link lost, another image back | the first frame up already has the new id, one `firmware` row with `was` |
| A row's wall time, hub started 0.7 s before the daemon | off by at most 0.03 ms, in two sessions one after the other (a new daemon and a new log each) |
| The drop event in normal use | 0 events in 40 s with 160 board state changes |

By reading:

- **Drop event:** at most one a second for each client, and only with the client's queue under half full. It allocates on the IPC thread. The commit does not touch the realtime thread, which still pushes to a fixed ring of 64 and counts what does not fit.
- **Old recordings:** no recording holds telemetry frames, so none is decoded with the new layout. Tapes from before pin firmware 0, which the catalog prints as `-`. Logs without `link_t` are read as before.
- **Clock step:** the wall clock is read once per raw segment (32 MB). Rows after a step keep the old wall clock until the next segment opens. This was so before the train.

## Planted faults

45, one temporary commit each: 18 in Rust, 27 in Python.

| | Caught by the train's tests | Caught with the new tests |
|---|---|---|
| Rust | 15 of 18 | 18 of 18 |
| Python | 16 of 27 | 26 of 27 |

The one left (`Rises.clear` keeps the id) changes nothing: a machine opens once, with a fresh `Rises`. "Caught" is judged by the daemon's Rust tests and 12 Python files on these paths, not the whole suite.

Survivors that mattered, now held:

- **The drop report ignores a full queue:** it would end the session of a client that is only late, and so stop the platform (`5695adb6f`).
- **A STATUS kept past a link loss, a row for id 0, a message while the link is down:** no test took the link down (`b69a57a2c`).
- **The clock line taken at its arrival:** the test allowed 0.55 s for a 0.5 s delay (`38d9187f0`).
- **An anchor with a null monotonic time:** without the check the host's IPC reader would end, and the session with it (`38d9187f0`).
- **The segment chosen, the clock's scale, a log without `link_t`, the clock `scan` and `plan` read:** `38d9187f0`.
- **A longer frame read by the Rust decoder**, which only tests use (`5695adb6f`).

## Checks on `cloud/train2-wire`

- Rust `sp2-daemon` tests: all pass. That run was before the last Python-only edits.
- 205 Python tests on these paths: pass.
- Lint over my commits, every tier: one red, `tests/test_recalibrate.py` above.

## Decided, and different from the brief

- The shadow replay fault is older than the train. I fixed it here because it has #1892's cause and needs the `link_t` that commit adds.
- No GitHub issue filed: everything found is in the train or fixed on the branch.
- One comment in `protocol/events.rs` corrected: the IPC thread can be the late one too.

## Not verified

- The real board, macOS, and the emulated hub (the `joins` lens).
- A live IPC thread that is late: the drop count was seen only in unit tests.
- A real step of the wall clock.
- A whole shadow replay with a calibration change in it.
