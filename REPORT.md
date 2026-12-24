SHIP to the real machine (lens `engine`, 68f202b2c): I found no fault in the joints under `rtcore/`, the filter or the plate samples. The branch cannot land yet: `npm run lint` is red on it for reasons that are not behaviour, listed next.

## What stops it from landing

| `npm run lint` on 68f202b2c | where | state |
|---|---|---|
| a module over 500 code lines | `tube.rs`, 516 (and `modes.rs` has 566, its baseline names 571) | fixed on `cloud/balance-engine` |
| two imports inside functions with no reason given | `control/balltests.py` lines 127 and 145 | **open**, the host side's |
| strict types, 24 errors | `control/balancer.py`, `control/reference.py`, `tests/test_ballrun.py`, `tests/test_balance_reference.py`, `tests/test_balltests.py`, `tests/test_balltest_emu.py` | **open**, the host side's |

`cloud/balance-engine` has two commits: the one missing test, and the tube's tests moved as they are to `tube/tests.rs`. No line that runs on the machine changes.

The branch did not move while I read. "Base" below is 0cd86b735, where the range starts; `origin/main` is 147 commits older.

## What was run

The first table is the closed loop: the host's own law, ball filter, gate, test programs, ending and command-age rule, sending a target every 8.5 ms to the daemon's own engine at 800 Hz, with a light plate and ball. All runs use the same bench; only the engine differs.

| set | this branch | base | `origin/main` |
|---|---|---|---|
| G1 3 4 5 6, H1 3 6, F1 3 5 6, on time | 36 | 12 | 12 |
| G6 H6 F5 F6, one late tick, two in a row, or every spacing different | 96 | 24 | 24 |
| G6 H6 F6, camera gaps of 0.1 to 0.4 s | 30 | 9 | 9 |
| random targets every 0.05 to 2 s, pushes to 300 mm/s, three balls | 60 | 60 | 15 |
| Stop at a random moment | 60 | 15 | 15 |
| three trials one after another | 12 | - | - |
| `--ctl share=0.1` or `0.3` | 8 | 8 | - |
| **runs** | **302** | **128** | **75** |
| trips, refused targets, shortfalls, unverified steps | 0 | 0 | 0 |
| ticks outside the 1.5 mm ball | 0 | 0 | 0 |
| balances ended by the command-age rule | 0 | 0 | 0 |
| most the board read, deg/s² (guard 5000) | 3311 | 1621 | 1510 |
| ball at the rail, random set, same 60 runs | 34 | 38 | - |

The random set is far harder than any level, so the ball often reaches the rail there. In the 45 other pairs without a Stop that was 0 runs here against 3 on the base.

The second table is the engine alone under random orders: targets that move, jump, run along the edge of the cone or step 6 mm off it, holds and stops in motion, new trials at once, a silent host for up to 0.3 s, ticks of up to 100 ms.

| | this branch | base |
|---|---|---|
| runs of 12 s | 128 | 32 |
| trips | 0 | 13 (all the Jump guard) |
| ticks outside the ball | 0 | 387 |
| most the board read, deg/s² | 4394 (budget 4398) | 2072 |

48 more runs of that kind also took the cone away in motion or fell silent for 1.2 s: 4 trips here in 48, 5 on the base in 24, each on a stream that had no cone at the time (see the end).

**On the emulated hub** (the daemon itself and the board's firmware, quarter speed), tests F6 and H6 with seeds 0 and 1: all four passed, no trip and no tube exit logged, the age at most 4 ms. H6 seed 1 first failed by 0.07 s (back after 1.567 s, asked 1.5) while I ran the lint beside it; the hub marked its loop as too late to count, and alone it passed. `test_command_age_emu`, and the unit tests of the age, the push, the meter, the settings and the player, pass.

## The questions

**Does F6 or H6 use the whole crank budget?** No. One late tick, two, or three in a row, at each of 12 moments of F6's lap and of H6's catch (runs with one seed):

| worst case | F6 | H6 |
|---|---|---|
| on time: read, deg/s² | 2236 | 3094 |
| one tick of 25 ms | 2236 | 3094 |
| two of 25 ms | 2522 | 3094 |
| three of 25 ms | 2830 | 3094 |
| one of 60 ms | 2490 | 3359 |
| two of 60 ms | 2851 | 3359 |
| most one frame turned a crank, deg (guard 2) | 0.88 | 1.32 |
| fastest crank, deg/s (engine's limit 74.3) | 76.0 | 75.1 |

- **The nearest limit is the crank's speed**, not its acceleration. A hard catch stands at the engine's 74.3 deg/s when ticks are late; on time it reaches 59. The few readings above 74.3 are on or after 60 ms ticks. The engine then slows the plate; it does not trip.
- **The Jump guard is the nearest trip.** The engine lets the longest tick turn a crank 1.86 deg of its 2. That is the design, and it held at 1.86 in the random orders.
- **A camera gap of 100 ms** changes nothing the engine sees: it read 3026 deg/s² at most, over gaps of up to 0.4 s.
- **The law never asks for more than the engine gives.** With the law driven from cap to cap in 12 directions the plate is 14 ms late, against 31 to 54 ms on the base. With `share=0.1` the law may ask 103 deg/s; the engine holds it to 75 and the plate is up to 16 ms late.

**The three motors of one bus together.** Computed from the commanded motion with the host's own model of the machine, without friction:

| | F6 | H6 | G6 |
|---|---|---|---|
| one motor, A (setting 3.0) | 0.17 | 0.20 | 0.20 |
| three motors of a bus, sum, A | 0.36 | 0.38 | 0.36 |
| all six from the 24 V supply, A | 0.03 | 0.04 | 0.04 |

The faster engine adds about 0.03 A to one motor. The legs do not come near a limit together.

**The command's age.** Never negative in any run. It counts from the last target followed while the filter brakes, is absent in a hold, and starts anew with a new trial, also one begun in motion. At the edge of the cone, with the law's own targets, it stays at 12 ms or less at every spacing. The largest in closed loop was 106 ms, in a host silence of 100 ms; 126 ms sustained for 0.56 s would end the balance.

**The time a tick takes** fell: at most 84 µs here against 180 on the base, for the same orders on this machine (a period is 1250 µs).

## Faults put in

34 faults, one at a time, against all of `sp2-core`'s tests (`mut.py` has the list): 32 caught, 2 lived.

| lived | matters? |
|---|---|
| `can_stop_at` reads the board's budget in place of the stream's | Yes, for a stream with no cone. Test added: red with the fault, green without. |
| `stops_at` looks at the end of the brake only, not at the way there | No. 48 random runs at the edge came out identical: the brake goes straight and the cone is convex. |

## Seen, not new

- A stream with **no** cone still trips the Jump guard on a 25 ms tick, here as on the base. Filed already: #1942. A balance gets there only by losing its cone (#1903, #1949).
- Off the cone, the age can drop to the newest target for one tick and return. The aim really does so; the base does it too.
- The age a balance may have (126 ms) counts the drives' lag and not the pose filter's own 15 ms. On the base it left out more.

## Decided, and different from the brief

- The daemon's motion runs at 800 Hz in this branch, not 400, so that is what I drove.
- "At least 300 runs, compared with `origin/main`": 302 here, 75 on main and 128 on the base. The base matters more, for main lacks the age and much else.
- I called the open lint errors the host side's and left them: they are in that lens's files, and it may be changing them now. No issue filed: they are this unlanded branch's own.

## Not verified

- REAL. The plate in the bench follows its command with a lag of 5.4 ms and has no legs, backlash or trim, so the trim's ramp on top of a crank at its limit is covered only by the unit test of the limit.
- The supply's own rating: the repo does not record it. The currents leave out friction and the drives' own idle draw.
- The tick times are this machine's, not felix's.
- Ticks later than 60 ms in closed loop, and a host stall of 250 ms or more (#1949).

## Run it again

`review-scripts/balance-engine/`: build `bridge/` against a checkout for each engine, then `setup.py`, `sets.py`, `more.py`, `phase.py`, `lagdir.py`, `edge.py`, `fuzz.py`, `supply.py`, `timing.py`; `mut.py` holds the faults. The paths at the top of each file are this machine's.
