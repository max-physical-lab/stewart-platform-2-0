SHIP. No path a hub can be asked for gets past the check, and the law holds the plate on every path that passes; one hole only our own code could reach is closed on `cloud/path-read-refuse`.

Lens `refuse`. Read: `origin/path-ladder` tip `e8c8bd7b3` (`caf06c944` whole; of the second commit `host/session/ballplay.py` and `control/balltests.py`). Fixes: `cloud/path-read-refuse` f25336b0a, two commits on that tip; this report lies on top of them.

## The one fault (made it happen; fixed)

| `path("circle", 40, 2.5, ramp, 9)` | check before the branch | check on `e8c8bd7b3` | true most, mm/s² | with the fix |
|---|---|---|---|---|
| ramp 1 ms | refused (tilt rate) | **passes, reads 253** | 3.0·10⁸ | refused: `0.04 <= ramp` |
| ramp 2 ms | refused (tilt rate) | **passes, reads 253** | 7.5·10⁷ | refused |
| ramp 5 ms and longer | refused (cone) | refused (cone) | 1.2·10⁷ | refused |

`check` reads every 2 ms, so a ramp shorter than that lies between two samples. Changes and kicks got a shortest time (`OVER_S`, 0.04 s); the ramp did not, and only the removed rate bound had caught it. Not reachable from a hub: mode F's ramp is the constant 3 s. The plate was never in danger from it either (law sweep below, class `tinyramp`). So it is no reason to hold the branch back; take the fix with it. `evals/pathlimits.py` used a 1 ms ramp and now uses one lap; its table is the same to the last digit.

## What each handling asks (S: the smoother-step; derived, then checked by number)

| handling | acceleration | most |
|---|---|---|
| fade between curves p, q (`back`, `stop`, `change`) | p̈ + S″·(q−p)/over² + 2S′·(q̇−ṗ)/over + S·(q̈−p̈) | S′ ≤ 2.1875, S″ ≤ 7.513: at most 7.513·\|q−p\|/over² + 4.375·\|q̇−ṗ\|/over + the larger of \|p̈\|, \|q̈\| |
| run-up of a push v | v/over · x²(−60 + 180x − 120x²) | 4.648·v/over, 0 at both ends; goes back 0.1596·v·over |
| growth and shrinking | the same fade out of nothing | same formula, p = 0, over = ramp |

## Trying to get past the check

True value: a grid 50 times finer (40 µs). Cap 2252 mm/s², reach 100 mm, 400 passing random paths per row, 1 to 5 handlings each.

| paths | worst true / check | over the cap | reach missed by |
|---|---|---|---|
| handlings anywhere, overlapping, out of order | 1.007 | 0 | 0.000 mm |
| at the very start and end | 1.039 | 0 | 0.000 mm |
| all within 0.1 s | 1.024 | 0 | 0.001 mm |
| shortest `over` | 1.019 | 0 | 0.001 mm |
| ramp under 0.04 s | 7·10⁸ | **400** | 0.333 mm |
| F1 to F17 as drawn (3 seeds) | 1.000006 | 0 | 0.001 mm |
| built to fool it: 5 shortest changes at one moment, scaled to the cap (4312 paths) | 1.056, on the shortest ramp 1.088 | up to 9 % | |

One more that passes, before the branch as well: a 0.2 mm line gone round every 2 ms, exactly the check's own step (read 2199, true 3.9·10⁶ mm/s²). No level comes near, and the law's bounds hold there too, as they do not depend on the path.

The last row is harmless: the law clips what it wants to the cone. The comment at `OVER_S` said 2 % for all; it now gives both numbers.

F1 to F17, 200 seeds each, pass for all three balls (caps 2339, 2289, 2806 mm/s²; F17 asks 2196). The check takes 1 to 9 ms. F1 to F6 against the old file, 20 seeds: 7 344 000 numbers, 0 differ.

Tapes: old ones without the new fields read back the same. NaN, missing or wrongly typed fields raise ValueError or TypeError, or `check` refuses them. A turn count of 1.5 is cut to 1, as before the branch. Only `bench/ballrun.py` reads tapes, and nothing it reads goes to a machine.

## Do the two removed bounds leave anything the law does not hold itself?

No. The hub's own bound law (tennis ball, real IK), 110 paths that pass, 800 Hz ticks and jittered ones up to 30 ms, noisy estimate, ball lost at random, a rail. 88 of the 110 ask for more than the old rate bound.

| | most seen | bound |
|---|---|---|
| tilt | 0.85 | 1 (cone) |
| tilt rate / the law's own at that tilt | 0.9989 | 1 |
| crank acceleration / `A_PLAN` | 0.413 | 1 |
| crank speed, deg/s | 58.3 | 74.3 (the board's jump check) |

## Who can hand a hub a path

Only a level and a seed: `host/served/realmodes.py` `test_of` → `control/balltests.py` `program`, which refuses other names and seeds; the shape, size and times are constants. `ballplay.check` is called before the trial is installed.

Shown on the emulated hub through the command line, with three levels swapped for bad ones in the hub's process:

| level | answer of the hub |
|---|---|
| circle 100 mm in 1.2 s | refused: the path asks 2767 mm/s² of acceleration, more than the tilt cap gives (2289) |
| circle 103 mm | refused: the path asks 103 mm from the centre, past the reach (100) |
| push that is no number | refused: the path asks nan mm from the centre, past the reach (100) |

The pose before and after the three was the same, mode `idle`.

## Faults put in: 31 in `control/reference.py` and `check_path`

| | faults |
|---|---|
| caught by `tests/test_balance_reference.py` and `tests/test_balltests.py` as they were | 22 |
| **not caught**, now caught by new tests | 6 |
| badly written by me at first, written again, caught (new tests in the file) | 2 |
| for the fix itself (ramp bound removed), caught | 1 |

The six that got past: only the first push is made; `back` after a change uses the first curve's lap; `stop` the same; `check` reads only the first half of the path; a change with a NaN lap; a change with no vectors (the last two still failed later, with another error). `tests/test_ballplay.py`, a slower file, does catch the first; I did not run it on the other five.

| fault | caught by |
|---|---|
| acc-cross | `test_a_paths_speed_and_acceleration_are_those_of_its_position[back]` |
| acc-dds-gone | `test_a_paths_speed_and_acceleration_are_those_of_its_position[back]` |
| acc-dds-sign | `test_a_paths_speed_and_acceleration_are_those_of_its_position[back]` |
| asks-end | `test_check_reads_the_path_from_its_start_to_its_end[4.5]` (new test or case) |
| asks-grid | `test_a_handling_too_short_for_the_check_to_see_is_no_path[-1.0]` |
| asks-unkicked | `test_check_refuses_a_path_that_is_no_number` |
| at-late | `test_a_handling_that_is_not_on_the_path_is_refused[9.1]` |
| at-neg | `test_a_handling_that_is_not_on_the_path_is_refused[-0.1]` |
| back-lap | `test_a_path_is_taken_back_or_stopped_on_the_curve_it_went_over_to_last` (new test or case) |
| change-first | `test_a_path_stopped_rests_where_it_was_and_goes_on_from_there` |
| changes-unheld | `test_a_handling_too_short_for_the_check_to_see_is_no_path[-1.0]` |
| check-no-accel | `test_check_refuses_a_path_the_plate_cannot_give_with_the_numbers` |
| check-no-reach | `test_check_refuses_a_path_the_plate_cannot_give_with_the_numbers` |
| check-slack | `test_check_refuses_a_path_the_plate_cannot_give_with_the_numbers` |
| kick-early | `test_a_kick_is_a_run_up_that_leaves_the_path_at_its_speed` |
| kick-one | `test_every_kick_of_a_path_leaves_it_at_its_own_speed` (new test or case) |
| kick-over-p | `test_a_paths_speed_and_acceleration_are_those_of_its_position[kick]` |
| kick-replaces | `test_every_kick_of_a_path_leaves_it_at_its_own_speed` (new test or case) |
| kick-swap | `test_a_kick_is_a_run_up_that_leaves_the_path_at_its_speed` |
| kicks-unheld | `test_a_handling_too_short_for_the_check_to_see_is_no_path[-1.0]` |
| lap-unheld | `test_a_curve_that_is_no_finite_number_is_refused_wherever_it_comes_on_the_path[terms1-nan]` (new test or case) |
| later-sign | `test_a_path_taken_back_goes_the_way_it_came` |
| law-cap | `test_a_paths_check_by_the_law_is_against_its_own_limits` |
| law-nocheck | `test_a_paths_check_by_the_law_is_against_its_own_limits` |
| no-clip-high | `test_a_paths_speed_and_acceleration_are_those_of_its_position[back]` |
| no-clip-low | `test_a_paths_speed_and_acceleration_are_those_of_its_position[back]` |
| over-min | `test_a_handling_too_short_for_the_check_to_see_is_no_path[-1.0]` |
| own-lap | `test_a_path_changed_goes_over_to_the_other_curve` |
| ramp-any | `test_what_makes_no_path_is_refused[bad4-0.04` (new test or case) |
| stop-lap | `test_a_path_is_taken_back_or_stopped_on_the_curve_it_went_over_to_last` (new test or case) |
| terms-empty | `test_a_curve_that_is_no_finite_number_is_refused_wherever_it_comes_on_the_path[terms2-2.0]` (new test or case) |

## Decided

- The ramp is refused where the path is made, as changes and kicks are, not in `check`.
- `ballplay.check`'s text said it refuses "more of the plate than the law may"; it now says reach or cone.
- No new issue: nothing older than the branch turned up that needs one.

## Not verified

- Nothing on the real machine. The law sweep's ball is ideal, 10 paths per kind; the full simulator and the daemon under real paths are the `play` lens.
- A push during the growth or shrinking is scaled with the path while `ballplay` tells its full speed. No level does this.

## Checks

`npm run lint` rc 0 on `cloud/path-read-refuse` f25336b0a. The 73 test files the change touches (`source.affected`, depth 2): all rc 0, each with `tools/test-one.sh`, four at a time.

Scripts: `review-scripts/path-read-refuse/` on this branch.
