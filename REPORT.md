SHIP on behaviour: no mutant showed a defect in `c363112f4..20a500306`. But the lint gate refuses `20a500306` as it stands (module sizes, below), so it cannot land before that is fixed.

# Pose filter budget (#1906), lens `mutants`

The missing tests are on `cloud/budget-tests` (`82920ba60`, one commit on `20a500306`, tests only). No stream was found that breaks the filter; this lens did not search for one, lens `math` does.

## Mutants

One mutant at a time, in throwaway clones, against all of `cargo test -p sp2-core` (test profile at `opt-level=2` for speed).

| File | Mutants | Killed by the suite of 20a500306 | Killed only by the fingerprint | Survived | Left after the new tests |
|---|---|---|---|---|---|
| `engine/modes.rs` | 115 | 76 | 4 | 35 | 6 |
| `engine/crank_check.rs` | 64 | 45 (one by never ending) | 0 | 19 | 3 |
| `engine/region.rs` | 19 | 10 | 0 | 9 | 5 |
| `engine/tube.rs` | 24 | 17 | 0 | 7 | 1 |
| `tag_grid.rs` | 7 | 7 | 0 | 0 | 0 |
| `engine/tick/stream.rs` | 5 | 5 | 0 | 0 | 0 |
| **All** | **234** | **160** | **4** | **70** | **15** |

"The fingerprint" is `tick_time_split_parity`: a hash of every tick, which turns red on any change and was taken anew in this range. I did not count it as a test of the four numbers it alone held (the budget and the axis limits of a stream with no region), and ran the second round without it.

The suite already held the parts that matter most: `V_G` and its two ramps, the whole of the speed rule (dropped, one axis, signed sum, the largest instead of the sum), the reading of the step and of its stop, the brake's first step, cone or no cone forced, the end speed for the mean in a pose.

What it did not hold, and the new tests do:

| Survivors | Where the new test is |
|---|---|
| Budget, gains and axis limits of a stream, 10 % either way, in a cone and off it | `modes/tests.rs` `a_step_from_rest_takes_the_whole_budget_of_its_stream` |
| What a stop owes and whether there is one (`stop`, `planned_stop`) | `the_stop_an_axis_owes_ends_at_its_target_or_in_one_step` |
| Two stops over the budget; the clamp of a step upward; paid whole at equality | `stops_that_owe_more_than_the_budget_get_the_budget` |
| A stop inside a step; the envelope; no target, dust; an axis leaving its target | four tests beside them |
| 0.9 of `V_G` in the speed rule, 0.9 of `A_G` in the reading, the bound of a late frame | `crank_check/tests.rs`, first two tests |
| The reach within the longest frame (`too_fast`) | `a_step_never_ends_at_a_speed_that_leaves_the_reach_in_the_longest_frame` |
| The step taken when no stop is verified (`gentlest`) | `with_no_stop_within_the_budget_the_gentlest_one_is_taken` |
| The cap of the tick after a stop: 10 % up really reads 1.096 `A_G` | `the_tick_after_a_stop_reads_within_the_budget` |
| The gains at level, the step of the difference (1.0 for 1e-3), a cone the cranks do not reach | `region.rs` `the_gains_are_those_of_the_whole_cone_or_none` |
| The shared budget of the tube, a stop by a pose outside, the chain out of a brake | `tube/brake_tests.rs` |

## The 15 that are left change nothing that can be seen

| Mutant | Why |
|---|---|
| `shed`: `<` for `<=`; `propose`: `2 ahead <= v dt`; `allowed`: `owed > budget` for `>=` | at equality both branches give the same motion |
| `stop`: `v*v < 2 a e`; `too_fast`: `>=`; `in_region`: `<` | differ only where two computed numbers are equal to the last bit |
| `AT_TARGET` 10 % up, down | 1e-11 mm |
| `too_fast`: the filter for axes at rest dropped | an axis at rest adds exactly 0; it only costs solves |
| `too_fast`: `t.abs()` | `t` is a sum of absolute values |
| `GAIN_STEP` 10 % up, down; 26 azimuths for 24 | under the half percent the gains are held to |
| the cap 10 % up in `gains`; `nearest` dropped there | `nearest` brings a tilt past the cap back to it, and leaves one on it where it is |

## Python tests that drive the engine

With a real `sp2-daemon` built from each mutant. Baseline: 14 of 15 files pass; `test_rtclient_cone` failed once while the mutants ran beside it and passed 6 of 6 alone (#1960, a race in the test).

| Mutant | Files | Result |
|---|---|---|
| 12 of the 15 left, in one build | all 15 | all pass: nothing seen |
| cone budget 1.1 `A_G`; step clamp 1.1; cap after a stop 1.1; no `V_G` at all | 7 fast ones each | all pass |

So these Python tests do not guard this filter: even with the speed limit removed they stay green. The Rust tests are the guard.

## What has to be fixed before it lands

`tests/test_repo_rules.py::test_module_sizes_only_shrink` fails on `20a500306` itself, without my commit:

| File | Statements | Allowed |
|---|---|---|
| `rtcore/crates/sp2-core/src/engine/modes.rs` | 581 | 571 (baseline) |
| `rtcore/crates/sp2-core/src/engine/tube.rs` | 502 (503 with my `mod` line) | 500 |
| `rtcore/crates/sp2-core/tests/tube_region.rs` | 661 | 500 |

`tools/ship.sh` runs that gate, so it will refuse the branch. All other lint stages pass on `82920ba60` (`SP2_LINT_KEEP_GOING=1 npm run lint`). I left the split to the author: this review changes no product code.

## Decided, and what differs from the brief

- My tube tests are in a file of their own (`tube/brake_tests.rs`) so as not to add to a file that is over its size.
- The Python tests ran on 5 builds, not on all 234 mutants: about 2 minutes for the fast files and 13 for all 15, for each build. The four single ones were chosen as those a machine would feel most.
- The published build products were stale for this commit by `delivery.json` alone; I rebuilt that one file in the throwaway clone.

## Not verified

- The three of the 15 left out of the joint Python build (`AT_TARGET` up, `GAIN_STEP` up, `t.abs()`): each is the twin of one in it, or overlaps its line. They did run in Rust.
- That the 15 are equivalent is argued from the code, and backed by both suites staying green; it is not proved.
- The mutants are a list written by hand from the diff, not every one a tool could make.
- When `TiltRegion::gains` gives `None` for a cone in force, `take_stream` goes on with the gains of a stream with no region and no speed limit, and nothing says so. The host certifies the cone, so I do not expect it; I did not try it through the engine.
- `cargo test -p sp2-core` in the normal test profile on `82920ba60`: 28 binaries, 273 tests, 0 failed. Nothing was run on a machine.
