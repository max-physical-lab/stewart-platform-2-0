FIX FIRST: four small faults in what the operator is told, all fixed on `cloud/balance-host`; take its four commits and the host side can go to the real machine. None of the four endangers the machine.

Lens `host`. Read: `0cd86b735..3b1ad2bb1` (`train-balance` moved and was rebased while I read; I read each change). Everything ran on the emulated hub or the simulator; nothing on REAL or SIM.

## Faults, each with a test that was red before its fix

| # | Fault | How it was made to happen | Fix |
|---|---|---|---|
| 1 | `target` is accepted in the middle of a ball test. The ball leaves the test's path and the law is blamed. | Hub: `target 60,0` 9 s into F1: "55.2 mm rms off the path", failed. In H3: "push 2 was not made", void. | `1ba3d1a7b`: refused, "test F1 is running". The same F1 then passes (3 mm rms). |
| 2 | A ladder with no level in it reports a level as passed: `evals.balltests G --from 7` prints `G6`; `--from 3 --to 2` prints `G2`. Nothing ran. | Command line | `bd4cf19e5`: refused |
| 3 | `--kf`, `--truth` and `--ball` are dropped without a word with `--hub`. A run on REAL with `--kf accel=60` reads as that filter's, and is the hub's own. | Command line | `79c258b9a`: refused; `--ctl` takes the filter's settings on a hub |
| 4 | A test played in full and failed turns void when a drive trips while the ball is put down ("the run ended after 4.0 of its 4 s"). A void run is made again, so the ladder can pass a level it had failed. | Hub, test cut to 4 s: `fault 2 trip` in the ending of a failed G1 | `85248ccb7`: it stays failed. A run that kept every mark is still void, and says the program was played. |

## On the bench, before the first recorded run

**Do not send `move`, `park` or a second `mode balance` while a trial runs with no ball on the plate.** It is accepted, the trial's tape is lost, and every later recorded trial is refused ("another recording holds the ESP's AUX lines") until the hub is restarted. Happened on two hubs. The code is the same on `origin/main`, so it is #1955 and not fixed here. End a trial with `mode idle` or Stop first.

## The tests as an operator runs them

`power enable`, the tests, `power release`, seed 1, ball put down 50 mm out. All passed with 0 rail contacts and the ball seen 100 % of the time. The ball was left at rest within 9 mm of the centre and the drives went off.

| Test | Result |
|---|---|
| G1 | 6 of 6 points kept, settled in at most 0.67 s |
| G3 | 12 of 12 orders settled, at most 0.82 s |
| G6 | 105.5 mm out at most (rail: 120) |
| H1 | 8.6 to 9.1 mm out |
| H3 | 32 to 34 mm out, back in 0.69 s |
| H6 | 88 to 90 mm out, back in 0.83 s; the ball got 325 to 343 mm/s of the 300 asked |
| F1 | 3.1 mm rms, 11.4 mm at most |
| F3 | 5.9 mm rms, 10.9 mm at most |
| F6 | 9.7 mm rms, 14 mm at most, 47 ms behind |

G2 from the parked pose, ball 110 mm out, also passed; its start took 2.8 s of the 10 s allowed. The tapes of G3, G6, H6 and F6 read back with `bench.ballrun` give the hub's verdict; the command's age was at most 6.3 ms of the 126 allowed.

## The questions of the brief

| Question | Answer |
|---|---|
| Page leaves on F5's path, or just before a push of H6 | Void, "no longer leads"; the ball at rest 2 and 5 mm from the centre |
| `power release` on F6's path | Drives off within 2 s, void. The ball rolls off, as with any release. |
| Stop during H6; `mode idle` on F6's path | Void, "stopped". After `mode idle` the plate holds its tilt and the ball rolls off. |
| Time up on a path | The path has shrunk to the centre by then: plate level 0.3 s later |
| `target`, or a path asked for, during an ending | `target` is refused (the train's own test). A path can only come with a new `mode balance`; not run in an ending. |
| Is a push learnt as a lean? | No. After H6 the learnt level was 25 mm/s² (0.2 deg) off on a level base and 51 (0.4 deg) off on one leaning 1.8 deg; after F6 and G6, 7 to 8. The ball was left within 7 mm, at rest. |
| `--ctl` beside a test | `H6 --ctl bias_max=300,e=5`: passed, back in 0.92 s, and the verdict names the settings. Settings the path cannot run under are refused before anything moves (`F6 --ctl share=0.004`, `F6 --scale 0.2`). |
| Client of `origin/main` | A plain `--secs` trial works. With `--disturb` its last `target` can fall in the ending, is refused, and the client exits without the verdict; the hub finishes the trial and keeps the tape. `--test` is unknown to it. Use the new client. |
| Bad requests | 47 on an enabled hub, all refused: 29 at rest (the setpoint did not move), 10 while a test ran (it ran on), 8 in the hold after it. `mode idle` and `mode move` with a `test`, `seed` or `ctl` (4) are accepted and the extra word is dropped. |

## Checks

| Check on `85248ccb7` | Result |
|---|---|
| `npm run lint` | rc 0 |
| `test_balljudge`, `test_trialmeter`, `test_ballrun`, `test_ball_ladder` | 117 passed (just before the rebase onto `3b1ad2bb1`, which changes one test file) |
| `test_balance_target` | 9 passed |
| `test_balance_ending_emu` | 5 passed |
| `test_balltest_emu` | 4 passed |
| fault 4 on the emulated hub, with the fix | "the point told at 0 s was reached after 0.628 s", failed, not void |
| `evals.balltests G H F --hub … --from 5 --to 5 --runs 1` | `G5 H5 F5` |

## Decided

- Fault 4: only the failure is kept. Whether a run that kept every mark should count as passed although the machine tripped afterwards is the author's to say; I left it void.
- The parts' earlier faults (ending, learnt level, release) were fixed in the train while I read. I read those fixes and found no new fault in them.
- This report sits on the branch of an older review with the same name; that review's files are in its history.

## Not verified

- REAL and the SIM hub; the control page in a browser (by reading: it shows a balance, and says nothing of a test, its level or its time).
- One seed per test, on a loaded 4-core machine: the emulator ran at a third to a half of real time.
- Levels 2, 4 and 5 beyond single runs of G2, G5 and H5 (passed).
- No mutants of my own: the brief asks them of the other lens.
