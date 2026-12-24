SHIP: the bound is applied right, ordinary balance is not worse, and no steady load I could make loses the ball. One statement of the derivation is wrong (static friction is left out); it costs millimetres, not balls.

Review of e65328d3e, lens `filter`. Nothing on `push-bias` was changed. The product code of this branch is e65328d3e's; it adds this file and `review-scripts/filter/`.

## Is 600 mm/s² right?

The filter needs the bias in the units of its own model, g/(1+k) with the k the host believes. For the bench's tennis ball g/(1+k) = 6329 mm/s².

| what the bias must hold | mm/s² | against 600 |
|---|---|---|
| base lean 1.8° / 3.5° (tennis) | 199 / 386 | under |
| tennis rolling + lean 1.8° / 3.5° | 312 / 499 | under |
| any sampled ball rolling + lean 1.8°, host believes tennis | up to 591 (4000 balls) | under, just |
| the same, host believes golf | up to 654, 1.5 % of balls over | over, a little |
| any sampled ball rolling + lean 3.5° | up to 778, 21 % over | over |
| tennis **at rest** (breakaway 3.9°) + lean 1.8° | 633 | over |
| any sampled ball **at rest** + lean 1.8° | up to 864, 53 % over | over |

So 600 is the sum for a ball that rolls. A ball that sticks needs its breakaway resistance, and the integral action exists to break exactly that ball loose. The module docstring ("a ball's resistance (up to ~400 mm/s²)") and `test_the_bound_leaves_room_for_the_lean_and_the_resistance_of_any_ball` count only `roll`, not `roll_s` of the same `hw/ballsample.py`.

What happens past the bound: the law settles at a finite tilt instead of winding up, with 0.073 mm of offset for each mm/s² past it (from its gains, ω = 18.6 rad/s), on top of the 8 mm rest zone. The worst sampled ball aligned with 1.8° would then stand about 19 mm further off: a slow offset, never a lost ball. Usually the ball is not that badly aligned, and the runs below show the bounded filter as good or better, because it no longer breaks the ball loose and throws it past.

## Is it applied right?

- It is cut after the correction, on the vector (direction kept), before the replay. Between frames the bias is constant in the model, so the replayed states are within it too. The first frame starts at 0, `restart` forgets the state.
- The covariance does not depend on the data in this filter, and the noise estimate comes from the frames alone, not from the innovation. So a cut bias neither grows nor shrinks P or the gain: P is the same with and without the bound, and stayed positive definite (least eigenvalue 0.08) through 12 s with a gap.
- What does go wrong at the bound is a constant velocity error. Position and velocity stay stable with the bias held (eigenvalues 0.70 at 60 fps).
- No windup: when the force ends, the bounded filter is back within 20 mm/s as soon as the old one or sooner.

Filter alone, 60 fps, 20 ms late, constant force for 10 s, no frames from 5.0 to 5.4 s (`clip.py`):

| force | steady error, old: mm / mm/s | steady error, new | worst error in the gap, old | in the gap, new |
|---|---|---|---|---|
| 400 | 0.20 / 3.3 | 0.20 / 3.3 | 5.8 mm | 5.8 mm |
| 600 | 0.20 / 3.3 | 0.20 / 3.6 | 5.8 mm | 1.3 mm |
| 900 | 0.20 / 3.3 | 0.68 / 20 | 5.8 mm | 32 mm |
| 1900 | 0.20 / 3.3 | 2.9 / 86 | 5.8 mm | 144 mm |

The one real cost: a force that lasts, is past 600 and coincides with a gap. Nothing on the plate does this for long: 900 mm/s² is a lean of 8° (tennis).

## Old against new, the same seeds (light loop)

| set | pairs | rail old / new | lost old / new | end p90 mm old / new | ends > 10 mm old / new | new - old, mm |
|---|---|---|---|---|---|---|
| plain | 120 | 0 / 0 | 0 / 0 | 9.7 / 9.7 | 39 / 39 of 480 | +0.02 [-0.01, +0.07] |
| pushed | 120 | 61 / 54 | 37 / 26 | 121.4 / 69.0 | 197 / 151 of 480 | -9.47 [-15.07, -4.38] |
| gap | 40 | 0 / 0 | 0 / 0 | 9.9 / 9.9 | 15 / 15 of 160 | +0.07 [+0.00, +0.17] |
| gap+push | 40 | 25 / 19 | 14 / 9 | 108.6 / 66.1 | 66 / 48 of 160 | -9.16 [-18.05, -1.22] |
| jitter60 | 30 | 13 / 13 | 5 / 5 | 26.4 / 39.9 | 44 / 40 of 120 | +1.74 [-3.45, +10.04] |
| swap.3 | 30 | 2 / 0 | 1 / 0 | 11.0 / 10.8 | 17 / 16 of 120 | -1.97 [-5.98, +0.17] |
| swap.8 | 30 | 0 / 0 | 0 / 0 | 20.0 / 19.9 | 29 / 29 of 120 | +0.00 [-0.02, +0.03] |
| lean1.8 tennis | 24 | 0 / 0 | 0 / 0 | 9.1 / 9.1 | 4 / 4 of 96 | +0.00 [+0.00, +0.00] |
| lean1.8 brk5 | 24 | 0 / 0 | 0 / 0 | 11.8 / 11.3 | 15 / 15 of 96 | +0.08 [-0.03, +0.22] |
| lean1.8 brk6 | 24 | 1 / 2 | 0 / 0 | 17.2 / 14.5 | 26 / 23 of 96 | -0.73 [-1.13, -0.32] |
| lean3.5 tennis | 24 | 0 / 0 | 0 / 0 | 11.5 / 11.4 | 20 / 20 of 96 | -0.02 [-0.09, +0.06] |
| lean3.5 golf | 16 | 0 / 0 | 0 / 0 | 5.8 / 5.8 | 0 / 0 of 64 | +0.00 [+0.00, +0.00] |
| lean3.5 rand | 24 | 0 / 0 | 0 / 0 | 11.0 / 10.2 | 16 / 11 of 96 | -0.53 [-0.99, -0.14] |
| lean3.5 brk6 | 16 | 2 / 0 | 1 / 0 | 16.6 / 12.8 | 23 / 16 of 64 | -3.94 [-11.57, +0.67] |
| lean6 tennis | 16 | 0 / 0 | 0 / 0 | 14.7 / 10.5 | 34 / 10 of 64 | -4.55 [-5.28, -3.75] |
| dent 3deg | 16 | 0 / 0 | 0 / 0 | 8.3 / 8.3 | 1 / 1 of 64 | +0.00 [+0.00, +0.00] |
| dent 6deg | 16 | 0 / 0 | 0 / 0 | 14.3 / 14.7 | 13 / 15 of 64 | +0.32 [-0.07, +0.78] |
| 1.8 tennis | 30 | 0 / 0 | 0 / 0 | 13.0 / 12.1 | 12 / 11 of 30 | -0.75 [-1.85, +0.27] |
| 1.8 brk5 | 30 | 0 / 0 | 0 / 0 | 17.5 / 15.5 | 27 / 21 of 30 | -1.36 [-2.44, -0.36] |
| 1.8 rand | 30 | 0 / 0 | 0 / 0 | 8.8 / 9.9 | 3 / 3 of 30 | +0.21 [-0.20, +0.72] |
| 3.5 rand | 30 | 0 / 0 | 0 / 0 | 12.4 / 8.7 | 6 / 1 of 30 | -1.67 [-2.86, -0.52] |
| lean1.8 brk6 more | 80 | 13 / 12 | 2 / 1 | 15.6 / 14.4 | 83 / 76 of 320 | -1.20 [-2.95, -0.23] |
| lean1.8 rand more | 80 | 0 / 0 | 0 / 0 | 10.9 / 11.1 | 57 / 57 of 320 | +0.04 [-0.09, +0.20] |

`rail` = runs that reach 120 mm; `new - old` is the mean end distance from the target with a 95 % bootstrap interval. Without a push, 108 of the 120 `plain` pairs end at exactly the same distances.

The sets: `plain` and `pushed` draw all from the seed (half tennis, half sampled balls; 60 fps or the rig's rate; the plate on time or 40 ms late; half with late frames; lean up to 1.5° an axis). `gap` drops all frames for 0.45 s, `jitter60` delays each by up to 60 ms at 60 fps, `swap.3` and `swap.8` take the ball away for 0.3 or 0.8 s and put another one down. `leanN` is a base leaning N degrees in any direction; `brk5` and `brk6` are a tennis ball with a breakaway of 5° or 6°; `rand` is a sampled ball. `1.8 …` and `3.5 …` hold one target for 12 s; all others are told a new target every 3 s.

In all, without a push: 700 pairs, rail contacts 18 -> 14 (5 gone, 1 new), balls lost 4 -> 1. With pushes: 190 pairs, 99 -> 86 (16 gone, 3 new), lost 56 -> 40.

Sets whose interval lies above 0 (new worse): none.

## Full simulator (plate 40 ms late)

| case | pairs | rail contacts | result old | result new |
|---|---|---|---|---|
| move out and back, no push | 10 | 0 / 0 | within 20 mm in p50 0.61, p90 0.69 s; end p50 7.1, p90 9.1 mm | within 20 mm in p50 0.61, p90 0.69 s; end p50 7.1, p90 9.1 mm |
| push at rest to 200 mm/s | 22 | 0 / 0 | within 20 mm in p50 0.61, p90 1.04 s; end p50 4.4, p90 9.6 mm | within 20 mm in p50 0.62, p90 0.67 s; end p50 6.4, p90 8.6 mm |
| step test, breakaway 5°, lean 1.8° | 10 | 0 / 0 | end p50 6.5, p90 14.0 mm | end p50 6.5, p90 11.4 mm |
| step test, sampled balls | 10 | 0 / 0 | end p50 4.1, p90 6.9 mm | end p50 4.1, p90 6.9 mm |

## What I decided

- SHIP: balls that need more than the bound do exist, but in no set is the new filter measurably worse, and without a push it loses fewer balls (1 against 4). The largest mean losses, +0.32 mm in the 6° dent and +1.74 mm with late frames, are inside their intervals.
- I pushed harder than the author (several pushes of 50 to 300 mm/s a run, at any moment of a move), so both versions lose balls there. Only the comparison means something.
- Worth correcting in passing, not a condition: say in `control/estimator.py` that the bound is for a rolling ball and that one held by friction can stand off its target by up to about 20 mm more; name the test for the rolling resistance.
- No GitHub issue: the only finding is about this commit's own text.

## What differs from the brief

- The published built products were stale in `delivery.json` alone. I placed them through the script's test hook and regenerated that file with `python -m host.session.delivery`; `source.assetsfresh` then said fresh, before any full-simulator run counted here.
- The large sets are on the author's light loop (`review-scripts/push/lite.py`: the host's own Balance, gate, camera model, filter and law; a simple plate and ball). The full simulator confirms a smaller set.
- A dent is a force field of 3° and 6° greatest slope, 10 mm wide, 15 mm from the last target, not a changed plate.

## Not verified

- REAL. Nor a REAL tape replayed through both filters.
- Gaps, late frames, swaps, dents and leans past 1.8° on the full simulator: light loop only.
- The compiled kernel against Python with the bound active: that is lens `mutants`. On this machine `test_the_step_is_numpys` is skipped (its premise does not hold here). `test_ball_push`, `test_balancer`, `test_kfkernel` and `test_balance_sensing` pass otherwise.

## Run it again

`rv.py`, `steady.py`, `hold.py` and `more.py` need the author's `lite.py`, `pb.py`, `filters.py`, `late_plate.py` (`origin/cloud/push-bias-sim`) beside them on `PYTHONPATH`: `rv.py main|frames OUT.json`, `steady.py a|b|c OUT.json`, `hold.py OUT.json`, `more.py OUT.json`. `full.py JOBS.json` writes the jobs of the first full-simulator set for the author's `pf.py`; the second set is its case H at 200 mm/s, seeds 10-21. `derive.py`, `belief.py` and `clip.py` need only the repo.
