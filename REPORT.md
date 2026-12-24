FIX FIRST: no stream broke the board's rule or the jump guard in the cone, but targets that jump inside the cone still take the plate up to 3.5 mm off it. The commit and `docs/pitfalls.md` say never more than 0.75 mm, and the certificate allows 1.5.

Review of `c363112f4..20a500306` (#1906), lens `math`. This is one gap in the position promise, not in the guards. The code before these commits is worse on every count below, so if the balance law is the only source of cone targets, shipping with the claim corrected is a defensible choice for the coordinator.

## What to fix: the cone's position bound (`engine/tube.rs`, `Tube::in_region`)

| Search for the greatest distance from the cone (mm) | Streams | Greatest |
|---|---|---|
| 20a500306, targets jump anywhere in the cone, climbing | 72,069 | **3.50** (then 3.36, 3.19, 2.82) |
| 20a500306, same, random only | 3,000 | 1.32 |
| 20a500306, targets no faster than the law's 52.6 deg/s, climbing | 134,721 | 0.78 |
| 20a500306, law-like targets (52 deg/s, 1500 deg/s²), random | 4,200 | 0.92 |
| c363112f4 (before), targets jump, climbing | 28,355 | 12.40 |

Replay: `cd review/budget-math && cargo run --release --bin evo worst`. It ends at 3.503 mm with 15 tube exits and no trip. At its worst the plate leans 22.0 deg where the cap is 21.2; that angle alone is 2.2 mm in the ball metric, so no other pose of the cone is within 1.5 mm.

Why it happens, from the trace (t = 0.348 s):
1. The filter stands 0.457 mm out, braking, and the target jumps along the edge.
2. In steps of 1.25 ms its brake would end at 0.702 mm. The tick that comes is 25 ms, and in steps of 25 ms the same brake ends at 0.870 mm. An axis that comes to rest inside a long tick keeps its share of the budget until the tick ends, so the other axis stops later. A stop costs the same at every spacing for one axis, but not for two that share a budget.
3. 0.870 is over `AIM_MM`, so `in_region` returns `None`, and `aim` falls back to the chain. That chain is only [nearest cone pose, target], so the target is taken with no check of the turn or the brake. The filter speeds up along the edge and passes 1.5 mm on that same tick.
4. From then on it is outside `AIM_MM`, so every later tick takes the same unchecked way.

The comment on `in_region` gives another reason (the crank check's cut). On the tick that leaves the ball the check cut nothing.

Tried on a throwaway copy, all three together: check the brake at the longest tick too; brake when no brake ends inside; keep braking while outside and moving. The greatest distance fell to 1.12 mm in 23,000 climbing streams. The first two alone or in part were not enough (3.58 with only the second, 2.46 with the second and third). All but one of the `sp2-core` tests pass with it. The one that fails, `a_step_after_which_the_brake_would_leave_the_region_is_not_taken`, asserts the old fallback. This is a lead, not a finished fix: its effect on lag was only checked by the existing tests.

The present tests miss this because their stalls follow one fixed pattern; a test needs spacings drawn at random from 0.63 to 25 ms.

## What held

Every frame was judged by the firmware's own `fw_admit.c`, compiled unchanged, on the f32 angles and whole-µs tags of the wire. A second board lost 5 or 40 % of the frames. About 2 % of frames were sent twice.

| Streams on 20a500306 | Count | Board faults | Engine trips | Peak (deg/s²) | Greatest step (deg) |
|---|---|---|---|---|---|
| in the cone: jumps, targets that react to the filter's speed, sines, circles | 3,000 | 0 | 0 | 4394 | 1.8568 |
| in the cone, law-like | 4,200 | 0 | 0 | 4390 | 1.454 |
| in the cone, ticks of 25 to 250 ms mixed in | 1,500 | 0 | 0 | 4379 | 1.8568 |
| targets leave the cone and come back | 1,200 | 0 | 0 | 4394 | 1.8568 |
| in the cone, trim moving at random | 1,100 | 0 | 2 (#1954) | 4553 | 1.871 |
| takeover by a stream with no cone | 1,200 | 0 | 36 (#1942) | 4341 | over 2 |
| Stop, Hold, silence, another cone, no cone, in any order | 1,200 | 0 | 92 (#1942) | 4401 | over 2 |
| the same with trims, late ticks and board faults | 1,200 | 0 | 136 (jumps, as #1942) | 4408 | over 2 |
| host stalls of 0.25 to 0.4 s | 600 | 0 | 53 (#1942) | 4377 | over 2 |
| never a cone | 1,000 | 0 | 240 (#1942) | 2044 | over 2 |

- The budget is 4398 and the guard 5000; the cone's greatest step is 1.8568 deg (`V_G` × 25 ms). Climbing straight for the peak and for the step (26,228 more streams) reached 4398 and 1.857 and went no further.
- **#1942** is the known gap: a stream with no cone has no speed limit, so a 25 ms tick can exceed 2 deg. In a copy that exposes the filter's state (800 streams), none of the 34 trips came while the cone's limit was in force. These commits raise the rate for streams that never had a cone (68 of 250 against 53 before) and lower it where a cone was involved (20 of 300 against 111).
- Shortfalls and unverified steps were 0 in every family that stayed in the cone, left it for a while, or was taken over once. They appear where cone and no-cone streams are mixed, after a host stall, and in 5 of the 1,000 streams that never had a cone. The one traced is on the fixed gains; the old code shows them too.

## The derivations

1. **The weighted mean is true.** The board's reading is the integral of the path's acceleration against a tent over the two spacings. The tent is positive and its area is 1, whatever the spacings are, so a change of acceleration inside an interval, a stop, or a start from rest reads at most the path's own greatest. A lost frame only widens the tent. A repeated frame is dropped by its tag. It holds for the crank's true acceleration along the path, curvature included. The filter reads that only at the frames it sends, so between them the bound is measured here, not proved.
   - Past 25 ms the filter moves 25 ms' worth in a longer time, so the claim no longer applies. With the speed held to `V_G` I bound the reading at about 4400 near 26 ms, falling as the tick grows; the runs agree.
2. **The speed.** 2 deg / 25 ms = 80 deg/s, less two ramps of 0.05 rad/s (2.865 deg/s each) = 74.27. This is the engine's jump guard, not the board's: the board only clips, at 937.5 deg/s for 10 ms = 9.4 deg.

| Place in the cone | Greatest crank turn per deg of tilt | Tilt rate the rule allows | Law's greatest |
|---|---|---|---|
| level | 0.944 | 78.7 deg/s | 68.7 deg/s |
| 21 deg, along the lean | 1.193 | 62.2 deg/s | 52.6 deg/s |
| 21 deg, round the cap | 1.272 (1.318 as the rule sums it) | 56.4 deg/s | 52.6 deg/s |

   The room is 7 % at the worst place. By my figures the law asks up to 67 deg/s of crank there, not 64.
3. **Entry and exit.** The change of coordinates happens only at rest, so there is no speed to convert, and forgetting the last cranks there is harmless (point 1). A cone left at speed keeps its limits until the filter stands still.
4. **Numeric edges.** A NaN target is refused and a NaN clock trips cleanly. A tag 1 µs after the last is fine. **A tag equal to or before the last one faults the board** (45,000 deg/s² and more): the filter steps a whole period, the board drops the frame, and the next one carries two steps. The old code does the same. REAL's loop paces on a monotonic clock at least half a period apart, so I found no way to reach it there, and opened no issue.

## The gain

| | Lag |
|---|---|
| Sines to ±10 deg at 1 Hz, ±5 at 2 Hz, ±2 at 3 Hz, every direction | 18.5 to 19 ms, of which about 4 is the 120 Hz target hold: the claimed 14.8 |
| Sweeps at up to the law's greatest rates, any direction | 18.5 to 19.5 ms |
| The same with a 25 ms tick every 40 | 28 to 35.5 ms |
| ±10 deg at 2 Hz (126 deg/s, over the speed limit) | 46 to 85 ms |

A tick costs less on the two REAL streams than before: median 16 to 19 µs against 39 to 51.

## Decided, different, not verified

- Decided: FIX FIRST, because the brief asks for the streams that break it and the certificate's 1.5 mm is what the collision proof rests on.
- Opened #1954 (`severity:mid`): the trim's ramp (`safety/level.rs`, untouched here) can drop its whole speed in one tick, 2269 deg/s² at 1.25 ms. That fitted beside the old budget of 2254 and does not beside 4398.
- Small, by reading only: `OVERSHOOT_IK` does not count the up to 6 solves of `too_fast`, so a tick with six moving axes could pass its stated ceiling by about 2 solves. The most seen was 859 of 864.
- `sp2-core` tests on 20a500306: 257 passed. Not run: the Python tests, `npm run lint`, the daemon's tests.
- Not verified: other rigs, a lash model, balls whose pivot lies more than 15 mm from this one, timing on felix, and the real spacing of REAL's ticks.
- The harness is in `review/budget-math/` (`adv FAMILY FROM COUNT`, `evo far SECONDS SEED`); it is for this branch only.
