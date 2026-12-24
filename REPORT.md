SHIP: no fault in e65328d3e. 7 of 38 mutants lived; the tests that catch them are on `cloud/push-tests` (b0b139850), so land that commit with it.

Lens `mutants` of the ball filter's bound (push recovery). Product code was not changed.

| what | result |
|---|---|
| Mutants of the bound itself, e65328d3e, the four named test files that exist | 35, 31 killed, 4 lived |
| Mutants of the way a trial's setting takes to the filter, the same files and `tests/test_modectx.py` | 3, all lived |
| The same 38 with b0b139850 | all killed |
| Tests on b0b139850 | `test_ball_push` 13 passed, `test_modectx` 12 passed; the unchanged code passes all five files |
| Tests on e65328d3e | `test_balancer` 12, `test_balance_sensing` 25, `test_kfkernel` 6 passed and 1 skipped |
| `npm run lint` on the tree of b0b139850 | rc 0 |

## The seven that lived on e65328d3e

| mutant | what it does | caught now by |
|---|---|---|
| `spec-ignored`, `spec-ignored-compare`, `spec-ignored-cut` | `_bounded` reads the default 600 in place of the filter's own `bias_max` (both places, or one) | `test_ball_push.py::test_a_trials_own_bound_holds_in_place_of_the_default_and_after_the_filter_starts_anew` |
| `lost-after-restart` | no bound any more once `restart` was called (another ball) | the same |
| `trial-not-passed` | `modectx.from_real` drops the trial's filter settings | `test_modectx.py::test_from_real_reads_the_session_and_scales_the_certified_cap` (one assertion more) |
| `mode-ignores-it`, `lost-ball-forgets-it` | `Balance` builds its filter without the settings, at the start or after a lost ball | `test_modectx.py::test_a_balance_keeps_its_filters_settings_after_the_ball_was_lost` |

All seven concern the trial setting or the restart. With any of the first three, or the last three, `bias_max` would be accepted in a trial and do nothing (or the
wrong thing) without a word: the way to undo the change on the real machine would not be there. The code does it right today; nothing held it.

## Killed on e65328d3e
Bound removed, 300, 500, 800, 1200; cut to half, to zero, with the wrong sign, with the ratio or the comparison turned round; one axis only (in the cut, in the norm);
norm as max, as sum, signed; each axis clipped alone; the speed or the whole state cut too; applied before the update, to the correction alone, only to the state now and not
to the history, only to what `state()` shows; only for frames on a tick, between ticks, the newest entry, or late ones; the name missing in `KF_TUNABLE`; the bias kept over a restart.

## Compiled kernel against the plain Python path, bound active
`control/kfkernel.py` does not know the bound and needs not: a step leaves the bias as it is, so what `correct` bounded stays bounded through the replay.

| | |
|---|---|
| The test's own run (seed 13): frames cut by the bound | 334 of 340 (fixed noise), 74 of 340 (adapting noise) |
| Largest difference at any tick, 30 seeds, 1.5 s each, `bias_max` 600 and 50 | 1.8e-12 (mm, mm/s, mm/s²) |
| The same without a bound | 3.3e-11 |
| Mutants of where the bound is applied, `tests/test_kfkernel.py` alone | 8 of 9 killed; `late-only` lives there because every frame of that test is late |

Not bit for bit: this machine is Linux, where the test allows 64 ulp at the end of its one seed. Of my 30 seeds with the bound at 600 one ended at 83 ulp
(largest without a bound: 34). It is rounding, not a fault, and the committed seed passes; a changed seed may need that allowance looked at.
`_Ref` in that test calls the product's `_bounded`, so it judges where the bound is applied, never what it does: `test_ball_push.py` does that.

## Worth knowing
- The bound has 18 mm/s² to spare over its own derivation (lean 198.8 + resistance 383.6 = 582.4 over 400 sampled balls). Whether that is the right sum is the lens `filter`.
- After a cut |bias| can read 600.0000000000001, one rounding over the "≤ bias_max" of `state`'s docstring. Nothing depends on it.

## Decided, and different from the brief
- There is no `tests/test_estimator*.py`. I added `tests/test_modectx.py` to the set, because the trial setting reaches the filter there.
- Three mutants are of unchanged lines (`host/session/modectx.py`, `host/session/modes.py`): the brief names "the trial setting ignored" and "the reset path".
- `npm run bootstrap` failed (rc 1, the published `delivery.json` is stale for this commit). I placed the published set past the judge
  (`SP2_PRODUCTS_JUDGE="test -d"`) and ran `npm run delivery` (6 min); the judge then said fresh, before any test counted here.

## Not verified
Bit equality on a Mac; the wider test suite; the emulator, SIM and REAL; whether 600 is the right number and what the bound does to ordinary balances (lens `filter`).

## Run it again
`uv run python review-scripts/push/mutants.py` from the root of a bootstrapped checkout (`REV=e65328d3e` judges the commit without the new tests), about 2.5 min;
`PYTHONPATH=. uv run python review-scripts/push/kernel_vs_plain.py`.
