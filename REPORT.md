SHIP: nothing in the joins moves the machine wrongly. Two faults around the bench hold are fixed on `cloud/train2-joins`; take them before or soon after the deploy.

Lens `joins`, read and run at `9f94b8851`. `train-1225` was rewritten while I worked. The last ten commits of its new head `6df9b0580` were not part of this review, among them `ffe85ff71`, which changes `host/safety/certify.py`.

## The gate

`9f94b8851` fails its own lint on four points. None is in what the machine runs.

| Check | Cause | On `6df9b0580` |
|---|---|---|
| `test_weaken` | `c4f3c1b3d` adds a skip and has no `Test-removed:` line | passes |
| `test_skip_rules` | the same skip declares no premise | not confirmed: my run there had no built assets |
| `test_module_sizes_only_shrink` | `tests/test_recalibrate.py`, 409 statements, limit 400 | file split by `1dae4abca`; check not confirmed there |
| basedpyright | `tests/test_sense_emu.py:42`, a watch that may be None | commit replaced by `3c8297db0`; not run there |

I had repaired the last three and dropped those commits when the new head turned out to carry its own.

## Faults fixed (`cloud/train2-joins`, each test red without its fix)

Both are older than the train. They matter now because #1886 shows the page the same fact.

| Fault | How it was shown | Commit |
|---|---|---|
| A watchdog pass that read the hold just before a person's Take control put it back afterwards. The page says "an agent" over the person's own lease; the next pass takes the hold for one that ran out, stops the person's motion and pins the idle park | forced in a test (the takeover inside the pass); not seen by chance. The window is a few instructions, so it needs a stalled watchdog thread | `94aaf9468` |
| With `hold.json` unreadable every command is refused and the words say to press Take control, but the page read "nobody" and showed no such button. Every page also got the same error about 20 times a second | real page on the emulated hub: 175 errors in about 9 s; after the fix one error, the button, and the takeover works | `b7aaae8a7` |

Both apply cleanly to `6df9b0580`, where `tests/test_leasing.py` passes (42).

## What an operator sees

Emulated hub, a real browser page, the real client and keeper processes.

| Step | Result |
|---|---|
| Enable, Move, Stop in a Move, Enable, idle park | as it should; ends off at the park pose |
| Balance with no ball, then with one | runs; with no ball the trial fails and says why |
| A job takes the bench while a page watches | the page says "an agent", offers Take control, locks the rest, Stop stays open |
| Take control between the job's commands | two presses; the page leads and the job ends with code 3 |
| A job takes the bench under another client's Balance | the Balance goes on until the job lets go, then it is stopped and the machine parks |
| Keeper killed with -9 | the hold runs out, the drives hold, the reason is told, the next Move is taken |
| Hub restarted under a hold | the page comes back with the hold shown |
| Restarted again with the `/16` daemon | refused, both versions and the repair named; hub stays up and retries |
| Emulator killed | "link lost"; the hub does not take another board |
| Daemon killed | the hub says so and exits 75 |
| Routine paused, its client gone, `park --after 4` | script ended, parked, off |

## The other commits

| Commit | Checked | Result |
|---|---|---|
| #1883 fault snapshot | every reader in host, web, bench, docs | nothing asks for it; the one mention left is about the November bridge tool |
| #1885 zone | web, space, host | no reader left |
| #1900 ballrun | a recorded run with no ball, alone and pooled, with figures | report and figures written |
| #1905 #1926 storage, catalog | a missing record, with and without a copy's mark, `--since` before and after it | right words each time |
| `hwc` pin | the diff between the two revisions | only `backup.sh`, its tests and its `CLAUDE.md` |
| #1848 #1932 emulator speed | `SP2_EMU_SCALE` in every file | read by tests only |
| camd's thread class | threads alive when it is installed | the main one only, so none is missed |

Test files run and green: leasing, storage, catalog, idlepark, recalibrate, turnres, linkwatch, ballrun, vision_sensor, kernwarm, emu_parent_gone, hold_takeover, hold_hub, page_contract, real_fatal_exit, real_signals, client_hub, control_lease. After the fixes: leasing, hold_takeover, hold_hub, idlepark, page_contract, control_lease.

## Issues filed, not from this train

- #1946 (mid): `host.client script pause` never returns, and `--timeout` does not bound it. The pause itself works.
- #1943 (low): after a hub restart the page reads "ready" with Go open for 11 to 13 s while the hub builds. A Go pressed then was answered later with "Enable it first"; nothing moved.

## Decided, and different from the brief

- SHIP although faults were found: both predate the train, one needs a damaged file, the other a stall at one exact moment, and both end with the drives holding.
- The two fixes touch who may move the machine, so they need a second reader before they land.
- No mutants: the brief asks for them under `wire`.

## Not verified

- Anything of macOS: the thread classes next to the REAL hub's (the test skips here) and the emulator's held device name. No REAL hub was run.
- Balance quality: this machine ran the emulator well below real time, so no score here means anything.
- `recalibrate` through the hub, beyond its own tests.
- A full green lint of the fixed branch: it still contains `c4f3c1b3d`. With my three dropped commits on top, every other check passed.
