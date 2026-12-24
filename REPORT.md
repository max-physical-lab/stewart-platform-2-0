# FIX FIRST: three faults at the end of a Balance (lens `law`, 93122b713, #1923)

None of them endangers the machine. Each leaves the ball rolling, off the centre or on a plate at the wrong level, which is what the commit says cannot happen. Two have a small fix on `cloud/modes-law-tests`; the third needs a decision by the author. For a ball that was balanced for more than 2.5 s and not touched, the ending worked in all 63 runs on the simulator's plant.

## Faults

| # | Fault | Shown on | Fix |
|---|---|---|---|
| 1 | An ending soon after the ball was first seen lets the plate go to a level that is still mostly the base's. On a base that leans the ball rolls off. | full plant, 11 endings | `eff3454`, one condition: 11 of 11 then end within 6 mm, at rest |
| 2 | `target` is accepted while the ball is being put down. | emulated hub | `d4b51c2`: refused |
| 3 | A ball held off its target for about 1 s teaches a level base a lean of about 2 deg. | full plant with a rail; bench | not fixed, see below |

**1. The level is not learnt yet.** `learnt` starts at 2 s of the base's own level, and `_at_rest` does not ask how much the ball has added. The 11 endings came 0.4 to 2.5 s after the ball was put on, on bases leaning 1.6 to 2.5 deg; the level was still 0.9 to 1.8 deg wrong at the end. The fix keeps the ending going until `LEARN_S` is behind the level, inside the `END_S` it already has. Its price: a Balance younger than 6 s takes up to 5 s to end, even when the ball is at rest.

**2. `target` during the ending.** `host/served/realtarget.py` checks only that the mode is a Balance. On the emulated hub a `target 100,0` told 0.18 s into the ending was accepted; the wait ran out, the plate was held after 5.3 s, and the ball was left 103 mm out. On the bench, a client that goes on sending targets leaves the ball at 45 mm and 102 mm/s when the plate is let go.

**3. A held ball.** A held ball does not follow the tilt, so the filter reads the tilt, up to the 21 deg cap, as bias. `_learn` averages that in unbounded; only the mean is cut at `b0`. On a level base, ball held 30 mm out for 1 s:

| Case | Learnt (true: 0) | After the ending |
|---|---|---|
| plant with rail, tennis | 200 to 247 mm/s² (1.6 to 2.0 deg) | at rest, 2 to 7 mm out |
| plant with rail, golf | 211 mm/s² | let go at 49 mm/s, ends at the rail |
| plant with rail, golf, not held | 0 | let go at 22 mm/s, rests 47 mm out |
| bench, held 1.5 s | 234 mm/s² | rolls off |
| bench, held 1.5 s, then 9 s of balance | 162 mm/s² | rolls off |

The tennis ball stays on the plant because it breaks loose only at 3.9 deg there. The bench uses 113 mm/s² (0.9 deg) for a ball at rest too, so it is the harsher of the two. #644 gives at least 2.4 deg for the real tennis ball: one that has stopped would probably stay, one still rolling would not.

Proposed: bound each sample before the mean, in `_learn`: `bias = bias * min(1.0, self.kf.b0 / max(math.hypot(*bias), 1e-9))`. It takes the plant's 247 down to 83 mm/s² and keeps the bench ball on the plate for holds of 1 to 3 s; a true lean of 2.3 deg is then learnt up to 12 % lower. It is not on the branch for two reasons: `test_what_is_learnt_of_the_level_is_bounded_by_what_the_filter_believes` expects exactly 300 and would read 263, and it does not save the golf ball (71 mm/s² still rolls it to the rail).

## Randomized endings

141 on the full plant (tennis ball, no rail): ball up to 110 mm out, up to 500 mm/s, base leaning up to 2.5 deg any way, ended 0.05 to 6 s after the ball was put on. In 9 the ball was off the plate before `end`. The other 132, on 93122b713 as it is:

| Group | Runs | Ball outside 30 mm, 4 s after the plate was let go |
|---|---|---|
| balanced for more than 2.5 s, not pushed (camera lost in some) | 63 | 0 (worst 24.5 mm; let go at 8 mm/s at most) |
| balanced for 2.5 s or less, not pushed | 60 | 11: ten are fault 1; one had the camera lost for good at `end`, ball 87 mm out |
| pushed 100 to 400 mm/s around the end | 9 | 8: one is fault 1 (seed 420), seven were pushed after the plate had been let go |

Every ending with the ball outside 30 mm, or faster than 20 mm/s when the plate was let go. `s` is the time balanced; r in mm, v in mm/s:

| Kind, seed | Base deg | s | r, v when let go | r after 4 s | Cause |
|---|---|---|---|---|---|
| short 200 | 1.62 | 0.8 | 3, 1 | 54 | 1 |
| short 216 | 2.30 | 0.8 | 2, 38 | 2557 | 1 |
| short 217 | 2.15 | 1.0 | 2, 10 | 1517 | 1 |
| short 226 | 1.68 | 0.7 | 21, 55 | 2706 | 1 |
| short 228 | 1.65 | 0.6 | 6, 17 | 81 | 1 |
| short 229 | 2.20 | 1.1 | 2, 10 | 1026 | 1 |
| plain 501 | 2.49 | 0.7 | 6, 54 | 2572 | 1 |
| plain 511 | 2.37 | 0.8 | 5, 46 | 981 | 1 |
| goals 316 | 2.49 | 2.5 | 2, 2 | 140 | 1 |
| goals 317 | 2.34 | 0.9 | 3, 13 | 212 | 1 |
| kick 420 | 1.94 | 0.4 | 7, 35 | 1838 | 1 |
| blind 130 | 1.13 | 0.4 | 199, 305 | 1477 | camera lost for good at `end` |
| kick 424 | 1.86 | 5.0 | 30, 200 | 1109 | pushed after let go |
| kick 421, 422, 423, 425, 426, 427 | 0.2 to 1.6 | 0.9 to 5.4 | at most 5, 0.2 | 55 to 2964 | pushed after the plate was level |

No plate step was larger than the law makes elsewhere: the largest during an ending was 0.54 of the same run's own largest.

## The claims

| Claim | Result |
|---|---|
| at most 5 s after `end` | the wait is; the plate is level a little later (2.6 s at most in the random runs, 5.3 s where the wait ran out on the plant, 5.8 s on the bench) |
| learnt level at most 300 mm/s², inside the tilt cap | true: 300.0 was the largest |
| levelling at 10 deg/s | true of the first stage of the shaper; the plate itself reached 23 deg/s while it finished the motion it was in |
| the poses pass the guards | the commanded crank stayed at 1,651 deg/s² or less in the endings (room for a plan: 4,943) |
| the level comes from the last 8 s | a mean that forgets with 8 s: a 1.5 s hold still counts 9 s later |

## Checked, no fault

- Sign and units of `coast` and `_rest`: random leans in all directions end level.
- NaN: the filter drops a frame whose position is not finite, and I found no other way for one into the bias. If one came, `_learn` would keep it for good.
- A ball never seen: the plate goes to the base, as before.
- A ball lost for more than 0.5 s during the ending: the plate is let go at once, and a ball seen again is ignored. This is as designed.
- A hold taken while the plate still moves (the still-ball nudge no longer delays `levelled`): it brakes from the command's own speed (`host/session/brake.py`), so there is no step.
- First commit: 25 mode requests to the REAL parser. Bad `test`, `seed`, `scale`, or `test` with `secs` or `at`, are refused. The levels' points stay within 100.1 mm (3,000 programs drawn), inside the 105 mm reach.

## Decided

- The two fixes are on the branch because each is one condition with a red test. Fault 3 is left with its test red (`[1.5]`; `[1.0]` passes with fix 1 because that test's run is short).
- #1923 suggested bringing the ball to the trial's own point (`at`). The commit brings it to the centre. I took that as intended.
- Filed outside this task: #1948, a held ball is thrown off the plate when it is let go, because the bias has no anti-windup.

## Tests run

On `cloud/modes-law-tests` (`ce4aa31` tests, `d4b51c2`, `eff3454`): `npm run lint` passes. `test_ballplay` passes but for the red one above. `test_balance_target`, `test_balltest_emu`, `test_balance_evals`, `test_ball_ladder`, `test_ballrun` and `test_trialmeter` pass. On 93122b713 five cases of the new tests are red.

## Differs from the brief, not verified

- The published build products were stale in `delivery.json` only. I rebuilt that file here with `python -m host.session.delivery`; the check then said fresh.
- The simulator's plate has no rail. For fault 3 I added one at 120 mm as a spring force; the hand is a spring force too.
- The random endings used one ball (tennis), nominal drives and nominal camera. Golf ran only in fault 3's cases; ping-pong not at all.
- Not tried: a small `scale`, where the tilt cap falls below the learnt level's bound, and the way home at the start of a Balance.
- Nothing ran on the real machine.
