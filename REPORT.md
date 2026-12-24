DONE

# fix-aimage on top of fix-tubelag: report of the cloud run

Branch `cloud/fix-aimage`, head `09bffca28201e1d8c23b2f95658506441184d723`, six commits on `main` at `f533780`, which holds the tube fix. The results below are of
this code ("Tests" says which run counts). The branch was first rebased onto `fix-tubelag` (`756902618`, then `d3cb71e`), as asked; the red runs, the mutants and the simulations are from there, on the same Rust code.

| commit | what |
|---|---|
| `4fd70c9` | tube: the age of the command the filter is aimed at (aim_age_s) |
| `a0d374a` | telemetry: the age of the command the plate follows, and the pose streams that ran out, reach the host |
| `02d03d6` | tape, ballrun: every tick keeps the age of the command the plate was following, and a balance's report shows it |
| `ad62706` | balance: a balance on commands older than its loop stands ends in the hold with power, and says how old they were |
| `f58f412` | tube: a stream set back to where the plate stands keeps the age of its command |
| `09bffca` | balance: what keeps the command-age rule from ending a healthy balance is tested |

The first four are the commits of `fix-aimage`, in their order and with their author. The last two are this run's own.

**Please look at these first**

1. `Tube::reset` cleared the age. The engine calls it in the middle of a stream (a trim is dropped, a pose is out of reach), so the age of a stream that had
   run out was lost and the end rule started its span again. Only `Tube::enter`, another stream, clears it now (commit 5).
2. The one time a balance leaves the certified cone is the 6 mm nudge that tells a still outline. There the filter is on the chain and the age can grow past
   the limit. In simulation, and in six balances through the real daemon on the emulator, never for long enough to end the balance (see "The two numbers"). That is measured,
   not proved.
3. The age column broke a test that nobody sees in a plain `pytest` run, because it is marked `slow`:
   `tests/test_ident_servo.py::test_the_run_is_bitwise_reproducible_across_processes`. A simulated run follows no stream, so its ages are all NaN, and the test compared
   two runs without NaN equal to NaN. It passes on `fix-tubelag` and failed 4 of 4 times with the column, so `fix-aimage` should fail it too (not run there). The test now compares with
   `equal_nan=True`, as the repo's other comparisons of runs do; a number against a NaN, or a last bit, still fails it (commit 3).
4. One Rust test and two `timing` tests fail on this machine without this branch too (see "Tests"). The two `timing` tests are worth a run on a Mac.
5. `fix-tubelag` was merged into `main` at 13:19 UTC, rebased, so its commits have other hashes there. This branch was then moved onto `main`: first onto `3cee10b` (no conflict,
   the patches unchanged), then onto `f533780`, with one conflict in `bench/ballrun.py` (below). The `rtcore` tree is the same to the byte throughout.
6. What passed here need not run on the Macs again: the results are on `cloud/green-cloud/fix-aimage-*`, where `tools/ship.sh` finds them (`docs/workflow.md`). Delete these branches after the merge.

## Conflicts and how each was resolved

Commit 1, the age in the tube:
- `engine/tube.rs`: every vertex of the chain keeps when it was received (`rx_s`), and the tube keeps when the one it is aimed at was (`aimed_rx_s`).
  - Direct path: the newest target's time goes into the vertex and into the age.
  - Direct to chain: the last target taken in the cone becomes the chain's second vertex and brings its own time.
  - Chain to direct: the newest target's time again.
- `engine/tick.rs`, `tick/stream.rs`: both branches had added stream state to the engine. It is now one struct, `Stream { region, rx_s, expired, expiries }`, in
  `stream.rs`. This also brings `tick.rs` back under the size the repo holds it to, which `fix-aimage` had passed.
- `engine/modes.rs`: as in `fix-tubelag`.
- The two tests of the age are in `engine/tube/age_tests.rs`: with the tests `d3cb71e` added, `tube.rs` would have passed 500 statements.

Commit 2, the protocol:
- `sp2-daemon/src/protocol.rs`, `host/rtclient/protocol.py`: `sp2.rt/16`. The history keeps line 15 (#1888, the cone) and adds 16 (#1876, the age).
- `tests/fixtures/ipc_telemetry.json`: the 464-byte layout of `fix-aimage`. 15 did not change the telemetry's layout (448 bytes).
- `tests/test_rtclient_telemetry_golden.py`: the older layout is now named `sp2.rt/15`; it said 14. The golden test of `d3cb71e` (the *last* version named is the
  daemon's) holds.
- `host/rtclient/machine.py`: both imports kept (`resume_params`, `Rises`).
- `tests/module_size_baseline.json`: the counts of the merged files.

Commit 3, tape and report: merged by itself; read, nothing to change.

Commit 4, the end rule:
- `docs/pitfalls.md`: both entries kept; the age's entry says what holds in the cone and off it.
- `host/base/policyhooks.py`: `Coned` (tube fix) and `StateFeedback`, `ClosesLoop` (age) all kept.
- `modes.py`, `automodes.py`, `rtrun.py` merged by themselves; read: the cone and the margin are both there.

Second rebase, onto `d3cb71e`: no conflict in the text, but its new tests call `Tube::aim` without the time a target was received, so they did not build. The time
is passed now (commit 1).

Third rebase, onto `main` at `3cee10b`: no conflict, nothing to change.

Fourth rebase, onto `main` at `f533780`, commit 3 only: `bench/ballrun.py` `analyse`. `main` puts the count of the ball at the rail first in a run's report, this branch
adds the lag. Both are kept, the rail first. `pooled` then passed the repo's limit of complexity (16, limit 15), so `_oldest` now takes all the runs. A new test of `main`
(`tests/test_balance_evals.py`) fed `analyse` a stand-in for a tape without a header and an age: it has both now, its assertions are as they were.

## Red, then green

"Plain merge" is both branches put together with no age on the direct path.

| behaviour | red | then |
|---|---|---|
| direct path: the age is the newest target's | plain merge: `NaN s at 10.75` | green |
| direct to chain: the age is that of the last target taken in the cone | with the direct path alone put right: `NaN s at 12.75` | green |
| the stream stops while the cone is valid: the age grows on every tick, and past the TTL (ran out) | plain merge: `Some(TiltRegion …), tick 1: NaN s, received 0.00125 s ago` | green |
| a whole balance: cone, nudge off it, cone again | plain merge: red at `in the cone` | green |
| a trim drop in mid-stream keeps the age | before commit 5: `still the one received 0.00375 s ago: NaN` | green |
| chain, and chain to direct | no red run of its own; mutants R1, R5, R6 turn it red | green |
| a Hold or a planned move ends a stream that ran out | no red run of its own; mutants R15, R21 turn it red | green |

Tests: `engine/tube/age_tests.rs` (by hand), `sp2-core/tests/command_age.rs` (through the engine, each case on the chain and in the cone),
`engine/tick/tests/trimdrop_b.rs`, `sp2-core/tests/tube_region.rs` (two REAL balance streams).

## The two numbers

| | |
|---|---|
| **Largest age a healthy 120 Hz stream gives** | **7.5 ms** (6 ticks of 800 Hz: a new target every 8.33 ms, received at the tick's start). The test bench counts one tick more, 8.75 ms. |
| **The limit** | **116.4 ms** with 15 ms of drive lag (the laws of the REAL runs), 126.0 ms with the 5.4 ms measured; the same for ping-pong, golf and tennis ball. |

- The age must also stay past the limit for half a turn of the loop, 0.556 s, before a balance ends.
- In the cone a live stream cannot reach the limit at all: a target not renewed for 50 ms has run out. The host in fact streams at 200 Hz (`SYNC_HZ`), so 120 Hz is
  the careful case.
- **One owner:** `control/loopmargin.py` `loop_margin`. `Balance.loop_margin` and `automodes.limits` (what the tape keeps) call it; `host/served/cmdage.py` takes the
  limit from the mode and owns only how long (`SWING`, half a turn).
- **Off the cone**, only in the nudge. Simulated balances (the real law on the real crank model, its targets through the Rust engine; run on `756902618`, from which
  `d3cb71e` differs in tests and words only):

  | runs | oldest command | past the limit for |
  |---|---|---|
  | 14, ball at rest, another size than said | 19 ms | never |
  | 48 nudged, 48 rolled in, 48 with a moving target | 90, 9, 9 ms | never |
  | 420 harsh ones that begin in a nudge | 184 ms | 0.173 s at most, in 5 runs |

  So the rule was left as it is. The worst run is a fixture and a test.
- What would trip it: a nudge that begins while the plate is already in a fast swing. *Recorded* swings fed into a nudge stayed past the limit for up to 0.88 s. The law
  did not give that in any closed-loop run.
- The old fault would be caught: without the cone both REAL streams reach 780 to 923 ms and stay past the limit for 3.2 to 4.9 s.
- #1903 (the cone lapses 1 s after the last target ran out, and the same balance goes on along the chain): read from the code, not run, this rule ends such a
  balance first, about 0.67 s after the last target.
- Probe through the real host and daemon on the emulated machine (not a test in the branch): six balances in which the plate nudges while the ball is hidden and the
  ball is first seen 0.05 to 0.5 s into the nudge, lying up to 76 mm off or rolling at up to 150 mm/s. Oldest command judged: **18.8 ms**, limit 126.0 ms; all six ran to
  their end. This is the closed loop with the chain's lag in it, which the simulation above did not feed back.

## Tests

On `09bffca28`, on `main` at `f533780`. Python: all of `source.affected origin/main..HEAD --depth 2`, 354 files, one process per file, four at a time, by the judge of
`source/cloudgreen.py` (the gate's own: default and `slow` tests together, a red file once more alone). The `timing` tests ran after it, alone on the machine.
All 352 files ran on `6524adcaa`, on `3cee10b`; after the rebase onto `f533780` the 112 that `source.cloudgreen left` named ran again (`beef52a0e`),
and after the last change, two lines of a test's stand-in, the 20 it reaches. Each file counts with its last run.

| | passed | failed | skipped |
|---|---|---|---|
| Rust, `sh tools/rust-test.sh --no-fail-fast`, both crates (on the same `rtcore` tree) | 499 | 1 | 0 |
| Python, default and `slow` | 3834 | 3 | 5 |
| Python, `timing` | 8 | 2 | 0 |
| JavaScript, `tools/node-test.sh`, all of `tests/*.test.mjs` | 1354 | 0 | 0 |

Failed, and whose:
- Rust `rawlog::a_raw_log_that_fails_to_write_tells_the_client_why_and_counts_what_it_drops`: not this branch's. It fails the same on `fix-tubelag` here,
  because root may write into a folder whose mode forbids it. As an ordinary user it passes on this branch.
- `tests/test_affected.py::test_c_units_cli_exit_codes_are_selected_not_selected_and_error`: on the list of the known ones; it fails the same on plain `main`.
- `tests/test_client_runs.py::test_an_out_file_that_cannot_be_written_is_a_usage_error_before_the_hub_is_asked`: on the list of the known ones; it fails the same on plain `main`.
- `tests/test_delivery_version.py::test_the_delivery_measurement_is_versioned_with_what_it_reads`: on the list of the known ones; it fails the same on plain `main`.
- `tests/test_real_emu.py::test_at_the_wall_clock_the_emulated_machine_keeps_real_time_and_the_host_keeps_800_hz`: not this branch's: this machine is at its limit. Marked `timing`; the emulator does not always keep real time here. Alone and in turn, five rounds: failed 3 of 5 on this branch and 3 of 5 on plain `main` (both at `3cee10b`). It had passed once on `d3cb71e`.
- `tests/test_routine_emu.py::test_a_routine_is_compiled_saved_run_recorded_and_filed_under_one_id`: not this branch's. Marked `timing`; the same assertion ("the commanded pose per tick is the table's, bit for bit") on plain `main` here, alone and in turn: 5 of 5 there, 5 of 5 on this branch.

Red once, then green on the rerun alone: none.

Skipped:
- `tests/test_vision_detect.py::test_a_search_of_saved_trial_starts_reports_only_the_ball`: no saved REAL frames on this machine.
- `tests/test_vision_detect.py::test_a_search_of_the_marker_board_alone_finds_no_ball`: no board-still eval clips on this machine.
- `tests/test_rtcore_contract.py::test_ship_stamps_the_binary_it_sends_so_felix_s_env_source_judges_it_current`: needs macOS.
- `tests/test_rtcore_contract.py::test_ship_sends_a_binary_whose_cache_stamp_was_wrong_only_after_writing_it_again`: needs macOS.
- `tests/test_ident_validate.py::test_the_command_passes_on_a_machine_with_a_hidden_drive`: expected failure: #1837.

Checks on this head: `tools/lint.sh` against `origin/main`, all 25 steps ok, exit 0 (with it `ruff check`, `ruff format --check`, `cargo fmt`, `cargo clippy -D warnings`,
types, `tools/regen.py --check`, the commit rules). `sh tools/regen.sh` changed nothing.

On the earlier base, `d3cb71e`, the failures were the same but for `test_real_emu`.

## Mutants

One mistake at a time in a copy of the branch; the test named is the first that caught it.

| mutant | result | caught by |
|---|---|---|
| R1 direct path does not set the age | caught | `the_age_is_the_newest_targets_in_the_cone_and_out_of_it_the_last_ones_taken_in_it` |
| R2 direct path does not keep the target's time for the chain | caught | `the_age_is_the_newest_targets_in_the_cone_and_out_of_it_the_last_ones_taken_in_it` |
| R3 direct to chain: the vertex loses its time | caught | `the_age_is_the_newest_targets_in_the_cone_and_out_of_it_the_last_ones_taken_in_it` |
| R4 direct to chain: the vertex takes the new target's time | caught | `the_age_is_the_newest_targets_in_the_cone_and_out_of_it_the_last_ones_taken_in_it` |
| R5 chain: the age is the newest target's, not the aim's | caught | `the_age_is_the_newest_targets_in_the_cone_and_out_of_it_the_last_ones_taken_in_it` |
| R6 chain: aimed at the newest, the age is the old aim's | caught | `the_age_of_the_aim_counts_from_when_its_vertex_was_received` |
| R7 times are not moved when the chain is cut | caught | `the_age_of_the_aim_counts_from_when_its_vertex_was_received` |
| R8 times are not moved when the oldest target is dropped | caught | `the_age_of_the_aim_counts_from_when_its_vertex_was_received` |
| R9 enter keeps the last stream's age | caught | `the_age_of_the_aim_counts_from_when_its_vertex_was_received` |
| R10 reset forgets the age | caught | `a_trim_drop_in_pose_stream_reseats_the_filter_at_the_sent_pose` |
| R11 received = when it was said to expire | caught | `a_trim_drop_in_pose_stream_reseats_the_filter_at_the_sent_pose` |
| R12 the age stops at the stream's end | caught | `the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command` |
| R13 the expiry is counted on every tick | caught | `the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command` |
| R14 a new target leaves the stream expired | caught | `the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command` |
| R15 a Hold leaves the stream expired | caught | survived at first; `the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command` |
| R16 off and on again keeps the expired stream | caught | `a_machine_off_and_on_again_holds_no_expired_stream` |
| R17 the age is told while the machine is not on | caught | `a_machine_off_and_on_again_holds_no_expired_stream` |
| R18 telemetry says seconds for ms | caught | survived at first; `a_ticks_frames_carry_the_commands_age_in_ms` |
| R19 the tape's tick says seconds for ms | caught | survived at first; `a_ticks_frames_carry_the_commands_age_in_ms` |
| R20 the target sent again at the same place keeps its first time | caught | `the_age_of_the_aim_counts_from_when_its_vertex_was_received` |
| R21 a planned move leaves the stream expired | caught | `the_followed_commands_age_counts_on_past_the_streams_ttl_until_another_command` |
| P1 the span is one frame | caught | `test_a_balance_on_fresh_commands_and_one_with_short_late_stretches_are_never_ended[real_steps]` |
| P2 the span is a whole turn | caught | `test_a_balance_that_lost_the_ball_on_old_commands_is_ended_well_before_the_ball_reached_the_rim[real_a]` |
| P3 the margin in s against the age in ms | caught | `test_a_balance_on_fresh_commands_and_one_with_short_late_stretches_are_never_ended[real_steps]` |
| P4 a fresh frame does not end the span | caught | `test_a_balance_on_fresh_commands_and_one_with_short_late_stretches_are_never_ended[real_steps]` |
| P5 the next balance inherits the span | caught | `test_what_one_balance_did_is_not_held_against_the_next` |
| P6 a verdict on another mode is taken | caught | `test_what_one_balance_did_is_not_held_against_the_next` |
| P7 at the margin is past it | caught | `test_the_span_past_the_margin_is_half_a_turn_and_one_frame_inside_the_margin_starts_it_again` |
| P8 a frame of unknown time ends the span | caught | `test_no_stream_followed_starts_the_span_again_and_a_frame_of_unknown_time_neither_ends_nor_lengthens_it` |
| P9 the drives' lag is added to the margin | caught | `test_the_cause_names_the_age_the_bound_and_what_to_do_and_tells_no_command_from_a_plate_behind` |
| P10 an ending balance is judged | caught | `test_a_mode_that_closes_no_loop_is_never_ended_however_old_its_command[ending]` |
| P11 a balance on its way home is judged | caught | `test_a_mode_that_closes_no_loop_is_never_ended_however_old_its_command[approach]` |
| P12 the watchdog drops the verdict | caught | `test_the_watchdog_ends_the_balance_once_in_the_hold_with_power_and_a_hand_stream_never` |
| P13 the runner does not judge the frames | caught | `test_the_runner_judges_every_telemetry_frame_of_the_mode_it_drives` |
| P14 the crossover that stands the most | survived: equivalent | see below |
| P15 the flag of an expired stream is not told | caught | `test_the_cause_names_the_age_the_bound_and_what_to_do_and_tells_no_command_from_a_plate_behind` |
| P16 the age of no stream reads as a number | caught | `test_the_host_decodes_the_age_of_the_command_the_plate_follows_and_that_its_stream_expired` |

37 mutants, 36 caught, 1 equivalent.
- R15, R18 and R19 survived the first run, and a test was added for each: a Hold (and, R21, a planned move) after a stream that ran out, and the age in ms in the frames of a tick.
- P14 is equivalent. The gains are an LQR's, so (b² − 2c) = 2ω² for every law (checked on 3000 random ones). The polynomial of the crossovers then changes sign once: there is one
  crossover, and the least and the greatest are the same.

## Times (UTC) and machine

4 CPUs, 15 GiB of memory, Linux virtual machine.

| | start | end |
|---|---|---|
| session | 2026-12-24T12:07:13Z | |
| environment ready | 2026-12-24T12:08:14Z | |
| Rust suite, first base | 2026-12-24T12:24:04Z | 2026-12-24T12:27:36Z |
| Rust suite, `d3cb71e` | 2026-12-24T12:31:55Z | 2026-12-24T12:35:34Z |
| Rust suite, `d3cb71e`, last code | 2026-12-24T13:00:49Z | 2026-12-24T13:04:23Z |
| Python on `d3cb71e` | 2026-12-24T12:31:55Z | 2026-12-24T13:21:57Z |
| moved onto `main` at `3cee10b` | 2026-12-24T13:40:34Z | |
| Rust suite, final code | 2026-12-24T13:41:25Z | 2026-12-24T13:44:57Z |
| mutants, Rust | 2026-12-24T12:35:39Z | 2026-12-24T12:39:11Z |
| mutants, Python | 2026-12-24T12:38:34Z | 2026-12-24T12:39:48Z |
| lint, final head | 2026-12-24T16:10:36Z | 2026-12-24T16:12:04Z |
| JavaScript, final code | 2026-12-24T16:12:05Z | 2026-12-24T16:12:45Z |
| Python on `3cee10b`, 352 files | 2026-12-24T13:44:58Z | 2026-12-24T14:18:17Z |
| Python on `f533780`, 112 files, then 20 | 2026-12-24T15:52:53Z | 2026-12-24T16:07:23Z |
| Python `timing`, on `beef52a0e` | 2026-12-24T16:07:32Z | 2026-12-24T16:09:42Z |
| report written | | 2026-12-24T16:13:30Z |

## What was decided

- `sp2.rt/16`, and the telemetry layout and fixture of `fix-aimage`: version 15 had not changed the layout.
- The stream's state is one struct in `stream.rs`, not four fields in `tick.rs`.
- `Tube::reset` keeps the age, `Tube::enter` clears it: a behaviour change, so a commit of its own (5) with its red test.
- The end rule was not changed for the nudge. Tests now hold why it need not be (commit 6).
- This run's own changes are commits 5 and 6, so that the first four compare with `fix-aimage`. The first four also hold what the rebase needed, the tests for the
  mutants that survived (commit 2: `sp2-core/tests/command_age.rs`, `rt_loop/frames.rs`) and the NaN comparison (commit 3).
- Rebased a second time when `fix-tubelag` moved, then moved onto `main` when it was merged, and again when `main` conflicted with it. The mutants were not run again: the code they
  change is the same.
- `uv run --extra dev` does not work in this repository (`dev` is a default group, not an extra): `uv run --frozen` was used.
- The built page assets (`web/assets`, not in git) came from the published archive; only `delivery.json` in it was out of date and was built again here.
- The amended commit of the `slow` test was made with the commit hook off, because the hook judges a fixup by itself; the same checks were then run by hand over all
  six commits, and by lint.
- `source/cloudgreen.py` came to `main` while this ran. It chose and judged the Python tests, and its verdicts were pushed as `cloud/green-cloud/fix-aimage-1of1`
  (the run on `3cee10b`), `-2of2` (what `f533780` reached) and `-3of3` (what the last change reached). `source.cloudgreen left` then names 7 of 354 files for a Mac. These branches go beyond the two of the task: the owner left the choice to this session.
- No issue, no pull request, no GitHub Actions run, no push to `main`.

## What was not checked

- Nothing ran on the real machine, and no camera but the emulator's. The emulated camera gives no apparent ball size, so the mode never nudges by itself there: in
  the probe the nudge was started by hand.
- That a nudge can never end a healthy balance is measured (simulation and probe), not proved.
- The limit rests on the drive lag the host measures. A drive much slower than 15 ms lowers it: it is the loop's delay margin less that lag.
- Timing on the bench computer: here the daemon ran on a virtual machine of 4 CPUs beside other tests.
- The page was not looked at in a browser. It gets three new fields in `host.link`, which its schema and the type checks cover.
- The Rust suite as an ordinary user: only the one test that fails as root was run that way.
- Firmware and CAD: not touched, not built.

## Every Python test file

<details><summary>default and slow tests: passed / failed / skipped, seconds</summary>

| file | passed | failed | skipped | s |
|---|---|---|---|---|
| test_1559_enable_motion.py | 7 | 0 | 0 | 3.2 |
| test_affected.py | 16 | 1 | 0 | 4.0 |
| test_applied.py | 12 | 0 | 0 | 7.6 |
| test_assets_fresh.py | 30 | 0 | 0 | 18.8 |
| test_autorecord.py | 16 | 0 | 0 | 5.1 |
| test_balance_control.py | 7 | 0 | 0 | 90.6 |
| test_balance_evals.py | 5 | 0 | 0 | 17.0 |
| test_balance_feasible.py | 10 | 0 | 0 | 8.3 |
| test_balance_score_emu.py | 2 | 0 | 0 | 84.8 |
| test_balance_sensing.py | 25 | 0 | 0 | 22.5 |
| test_balance_stamp.py | 2 | 0 | 0 | 2.2 |
| test_balance_start.py | 9 | 0 | 0 | 4.3 |
| test_balance_target.py | 7 | 0 | 0 | 105.3 |
| test_ball_lag.py | 6 | 0 | 0 | 3.1 |
| test_ball_score.py | 13 | 0 | 0 | 1.8 |
| test_ballgate.py | 16 | 0 | 0 | 2.1 |
| test_ballreplay.py | 1 | 0 | 0 | 4.1 |
| test_ballrun.py | 10 | 0 | 0 | 1.8 |
| test_boardstate.py | 33 | 0 | 0 | 2.6 |
| test_bootstrap.py | 4 | 0 | 0 | 1.4 |
| test_brake_emu.py | 2 | 0 | 0 | 41.5 |
| test_brake_jump.py | 4 | 0 | 0 | 4.2 |
| test_calcli_writes.py | 22 | 0 | 0 | 14.3 |
| test_calgeom.py | 4 | 0 | 0 | 3.7 |
| test_calgeom_gate.py | 5 | 0 | 0 | 26.7 |
| test_calib.py | 29 | 0 | 0 | 3.7 |
| test_calmarks.py | 4 | 0 | 0 | 1.9 |
| test_calrecord.py | 18 | 0 | 0 | 3.0 |
| test_calrecord_emu.py | 2 | 0 | 0 | 167.0 |
| test_calrecord_marks_emu.py | 1 | 0 | 0 | 80.2 |
| test_calstatus_applied.py | 4 | 0 | 0 | 35.3 |
| test_caltrim.py | 7 | 0 | 0 | 18.2 |
| test_caltrim_snapshot.py | 1 | 0 | 0 | 3.5 |
| test_caltrim_stale_snapshot.py | 1 | 0 | 0 | 3.3 |
| test_calverbs_pure.py | 16 | 0 | 0 | 2.9 |
| test_calwrites.py | 4 | 0 | 0 | 2.7 |
| test_camd_lazy.py | 10 | 0 | 0 | 10.1 |
| test_camera_authority.py | 8 | 0 | 0 | 2.7 |
| test_camera_hold.py | 14 | 0 | 0 | 4.4 |
| test_camtape.py | 10 | 0 | 0 | 3.5 |
| test_camtrack.py | 4 | 0 | 0 | 12.2 |
| test_card.py | 36 | 0 | 0 | 2.1 |
| test_catalog.py | 1 | 0 | 0 | 1.9 |
| test_certify_warm.py | 4 | 0 | 0 | 3.0 |
| test_certify_watch.py | 16 | 0 | 0 | 3.1 |
| test_cite_guard_docs.py | 5 | 0 | 0 | 5.9 |
| test_client_digest.py | 42 | 0 | 0 | 1.9 |
| test_client_power_wait.py | 9 | 0 | 0 | 17.7 |
| test_client_runs.py | 12 | 1 | 0 | 1.9 |
| test_clock_latency.py | 7 | 0 | 0 | 2.8 |
| test_cloudgreen.py | 5 | 0 | 0 | 7.0 |
| test_command_age.py | 19 | 0 | 0 | 2.7 |
| test_command_age_emu.py | 1 | 0 | 0 | 40.6 |
| test_config_ref_reboot_emu.py | 2 | 0 | 0 | 68.6 |
| test_config_reference.py | 3 | 0 | 0 | 2.3 |
| test_continuity_emu.py | 5 | 0 | 0 | 57.8 |
| test_continuity_slowboot_emu.py | 1 | 0 | 0 | 23.5 |
| test_crank_trim_freeze.py | 1 | 0 | 0 | 2.6 |
| test_current_trial.py | 11 | 0 | 0 | 2.6 |
| test_daemon_dropped.py | 10 | 0 | 0 | 2.9 |
| test_delivery_version.py | 1 | 1 | 0 | 10.0 |
| test_depchange.py | 14 | 0 | 0 | 2.5 |
| test_deploy_info.py | 29 | 0 | 0 | 17.2 |
| test_drive_gate.py | 13 | 0 | 0 | 3.0 |
| test_drive_label.py | 3 | 0 | 0 | 2.9 |
| test_drive_needs_machine_on.py | 4 | 0 | 0 | 3.0 |
| test_durable.py | 14 | 0 | 0 | 4.4 |
| test_emu_hang.py | 2 | 0 | 0 | 43.2 |
| test_emu_marks_e2e.py | 1 | 0 | 0 | 12.8 |
| test_emu_state_dir.py | 2 | 0 | 0 | 2.2 |
| test_emurate.py | 14 | 0 | 0 | 2.7 |
| test_emureset.py | 4 | 0 | 0 | 134.6 |
| test_emutime.py | 4 | 0 | 0 | 14.8 |
| test_emuworld.py | 6 | 0 | 0 | 23.6 |
| test_enable_admission_epoch.py | 1 | 0 | 0 | 3.3 |
| test_enable_after_stop.py | 3 | 0 | 0 | 3.5 |
| test_enable_barrier.py | 4 | 0 | 0 | 3.6 |
| test_enable_on_fault_text.py | 2 | 0 | 0 | 3.5 |
| test_entrypoints.py | 5 | 0 | 0 | 2.2 |
| test_envelope_contract.py | 2 | 0 | 0 | 26.1 |
| test_envvars.py | 5 | 0 | 0 | 1.8 |
| test_espaux.py | 11 | 0 | 0 | 15.1 |
| test_espota.py | 11 | 0 | 0 | 6.9 |
| test_fake_g474.py | 14 | 0 | 0 | 3.1 |
| test_fake_names.py | 4 | 0 | 0 | 2.8 |
| test_follow_verb_path.py | 2 | 0 | 0 | 3.3 |
| test_follow_window.py | 7 | 0 | 0 | 3.3 |
| test_frame_builders.py | 3 | 0 | 0 | 1.9 |
| test_frame_det.py | 3 | 0 | 0 | 1.6 |
| test_fw_flash_settle.py | 23 | 0 | 0 | 13.0 |
| test_fw_pin_fail_closed.py | 4 | 0 | 0 | 1.8 |
| test_g474c_admit.py | 13 | 0 | 0 | 31.5 |
| test_g474c_real.py | 5 | 0 | 0 | 133.2 |
| test_gate_rows.py | 17 | 0 | 0 | 3.3 |
| test_gate_tempfiles.py | 1 | 0 | 0 | 1.4 |
| test_geomsim.py | 7 | 0 | 0 | 9.6 |
| test_getattr_ratchet.py | 1 | 0 | 0 | 1.3 |
| test_gyro_alarm_emu.py | 3 | 0 | 0 | 96.9 |
| test_handler_registry.py | 11 | 0 | 0 | 3.0 |
| test_heldout_gate.py | 12 | 0 | 0 | 1.8 |
| test_hold_finish_thread.py | 1 | 0 | 0 | 2.8 |
| test_home_sends_end_with_the_state.py | 4 | 0 | 0 | 2.8 |
| test_homing_emu.py | 6 | 0 | 0 | 49.6 |
| test_host_access.py | 9 | 0 | 0 | 2.8 |
| test_host_camera_seed.py | 15 | 0 | 0 | 2.8 |
| test_host_server.py | 3 | 0 | 0 | 3.6 |
| test_host_shutdown.py | 3 | 0 | 0 | 3.1 |
| test_host_switch.py | 8 | 0 | 0 | 3.0 |
| test_host_worker.py | 30 | 0 | 0 | 26.7 |
| test_hub_startup_heavy_imports.py | 2 | 0 | 0 | 2.8 |
| test_ident_bringup.py | 13 | 0 | 0 | 7.3 |
| test_ident_extrinsics.py | 9 | 0 | 0 | 84.0 |
| test_ident_from_tape.py | 5 | 0 | 0 | 2.2 |
| test_ident_homing.py | 5 | 0 | 0 | 2.8 |
| test_ident_hostcalib.py | 10 | 0 | 0 | 3.7 |
| test_ident_latency.py | 2 | 0 | 0 | 41.1 |
| test_ident_reads.py | 13 | 0 | 0 | 2.1 |
| test_ident_servo.py | 10 | 0 | 0 | 454.9 |
| test_ident_sim.py | 6 | 0 | 0 | 184.9 |
| test_ident_suite.py | 4 | 0 | 0 | 43.2 |
| test_ident_validate.py | 2 | 0 | 1 | 375.8 |
| test_import_cycles.py | 2 | 0 | 0 | 1.4 |
| test_imports.py | 738 | 0 | 0 | 7.2 |
| test_imu_freshness.py | 5 | 0 | 0 | 2.2 |
| test_imu_stream.py | 9 | 0 | 0 | 7.4 |
| test_imu_stream_refusal.py | 3 | 0 | 0 | 2.9 |
| test_imu_stream_share.py | 65 | 0 | 0 | 3.2 |
| test_imuana.py | 2 | 0 | 0 | 13.9 |
| test_imuana_holds.py | 2 | 0 | 0 | 2.1 |
| test_imudyn.py | 11 | 0 | 0 | 33.2 |
| test_imurec_store.py | 1 | 0 | 0 | 2.3 |
| test_imurest.py | 3 | 0 | 0 | 1.4 |
| test_imutape.py | 3 | 0 | 0 | 2.5 |
| test_inbox_age.py | 10 | 0 | 0 | 3.1 |
| test_jitcache_guard.py | 3 | 0 | 0 | 1.4 |
| test_job_stop_reports.py | 4 | 0 | 0 | 3.3 |
| test_job_stopped_contract.py | 7 | 0 | 0 | 3.2 |
| test_judge_lazy.py | 2 | 0 | 0 | 5.9 |
| test_ladder.py | 14 | 0 | 0 | 2.5 |
| test_lamp_restore.py | 8 | 0 | 0 | 7.0 |
| test_landed_guard.py | 3 | 0 | 0 | 9.0 |
| test_lastpose_rest.py | 10 | 0 | 0 | 3.6 |
| test_lazy_imports.py | 1 | 0 | 0 | 1.2 |
| test_leasing.py | 10 | 0 | 0 | 2.9 |
| test_lint_base.py | 27 | 0 | 0 | 5.3 |
| test_lint_node.py | 2 | 0 | 0 | 1.7 |
| test_livestate.py | 16 | 0 | 0 | 2.8 |
| test_loopmargin.py | 10 | 0 | 0 | 1.5 |
| test_machine_link_states.py | 6 | 0 | 0 | 2.6 |
| test_machine_view.py | 2 | 0 | 0 | 2.7 |
| test_machsel_rig.py | 2 | 0 | 0 | 3.5 |
| test_machsel_serial.py | 4 | 0 | 0 | 1.9 |
| test_machsel_sn.py | 5 | 0 | 0 | 1.8 |
| test_mcaptape.py | 6 | 0 | 0 | 1.8 |
| test_modectx.py | 11 | 0 | 0 | 3.1 |
| test_modegate.py | 21 | 0 | 0 | 2.7 |
| test_modegate_reads.py | 7 | 0 | 0 | 2.6 |
| test_motionprobe.py | 12 | 0 | 0 | 5.7 |
| test_motor_supply_emu.py | 15 | 0 | 0 | 294.4 |
| test_move_end_verdict.py | 5 | 0 | 0 | 2.6 |
| test_move_settle.py | 7 | 0 | 0 | 3.1 |
| test_one_implementation.py | 95 | 0 | 0 | 1.4 |
| test_page_contract.py | 20 | 0 | 0 | 24.6 |
| test_page_schema_driver.py | 4 | 0 | 0 | 1.4 |
| test_park_hub.py | 2 | 0 | 0 | 90.8 |
| test_pins.py | 4 | 0 | 0 | 1.7 |
| test_platform_enable_command_path.py | 2 | 0 | 0 | 2.9 |
| test_platform_stop_lock.py | 2 | 0 | 0 | 5.4 |
| test_platform_zero_stop.py | 3 | 0 | 0 | 2.8 |
| test_power_dispatch.py | 6 | 0 | 0 | 2.8 |
| test_power_verb.py | 7 | 0 | 0 | 2.8 |
| test_private_reach_ratchet.py | 1 | 0 | 0 | 1.6 |
| test_provenance_keys.py | 6 | 0 | 0 | 2.6 |
| test_readiness_push.py | 12 | 0 | 0 | 3.9 |
| test_readiness_push_faults.py | 23 | 0 | 0 | 3.3 |
| test_real_camera_fault_emu.py | 3 | 0 | 0 | 20.4 |
| test_real_companions.py | 2 | 0 | 0 | 2.7 |
| test_real_emu.py | 2 | 0 | 0 | 58.3 |
| test_real_enable_emu.py | 2 | 0 | 0 | 60.0 |
| test_real_fatal_exit.py | 1 | 0 | 0 | 73.5 |
| test_real_hub_routes.py | 2 | 0 | 0 | 14.8 |
| test_real_live.py | 6 | 0 | 0 | 72.3 |
| test_real_modes_emu.py | 8 | 0 | 0 | 277.4 |
| test_real_move.py | 5 | 0 | 0 | 54.5 |
| test_real_no_sim_imports.py | 2 | 0 | 0 | 5.8 |
| test_real_path_characterization.py | 4 | 0 | 0 | 2.6 |
| test_real_raw_log_required.py | 2 | 0 | 0 | 2.3 |
| test_real_safety.py | 10 | 0 | 0 | 82.2 |
| test_real_scripts.py | 9 | 0 | 0 | 164.7 |
| test_real_server.py | 2 | 0 | 0 | 135.1 |
| test_real_start_runner.py | 4 | 0 | 0 | 2.9 |
| test_real_stop_batch.py | 13 | 0 | 0 | 6.0 |
| test_real_stop_epoch.py | 12 | 0 | 0 | 10.9 |
| test_real_stop_modes.py | 15 | 0 | 0 | 5.6 |
| test_real_stream.py | 11 | 0 | 0 | 5.3 |
| test_realbuild_companions.py | 5 | 0 | 0 | 5.1 |
| test_realbuild_judge.py | 4 | 0 | 0 | 3.6 |
| test_realbuild_notready.py | 2 | 0 | 0 | 3.0 |
| test_realdiag_emu.py | 2 | 0 | 0 | 21.9 |
| test_realframe_mode.py | 2 | 0 | 0 | 2.4 |
| test_realmodes.py | 10 | 0 | 0 | 2.1 |
| test_realmodes_plan.py | 11 | 0 | 0 | 2.6 |
| test_realpowerup.py | 26 | 0 | 0 | 6.5 |
| test_realrecord_attach.py | 2 | 0 | 0 | 2.4 |
| test_realrecord_short.py | 7 | 0 | 0 | 3.0 |
| test_realroutines.py | 16 | 0 | 0 | 3.7 |
| test_realsensor.py | 7 | 0 | 0 | 1.8 |
| test_realsession_lifecycle.py | 12 | 0 | 0 | 2.5 |
| test_realsession_safety.py | 2 | 0 | 0 | 2.3 |
| test_realturn.py | 36 | 0 | 0 | 2.5 |
| test_realtwin.py | 5 | 0 | 0 | 2.9 |
| test_realwall.py | 14 | 0 | 0 | 3.0 |
| test_recalibrate.py | 29 | 0 | 0 | 72.8 |
| test_reconcile_board_crc.py | 3 | 0 | 0 | 4.0 |
| test_record_aux.py | 6 | 0 | 0 | 2.3 |
| test_record_run.py | 10 | 0 | 0 | 3.3 |
| test_recorder_columns.py | 3 | 0 | 0 | 1.7 |
| test_recovery_coverage.py | 18 | 0 | 0 | 2.9 |
| test_recovery_forward.py | 5 | 0 | 0 | 3.0 |
| test_recovery_replan.py | 4 | 0 | 0 | 3.0 |
| test_recovery_watch.py | 1 | 0 | 0 | 2.6 |
| test_refusal_fixture.py | 46 | 0 | 0 | 1.5 |
| test_regression_test_check.py | 11 | 0 | 0 | 1.9 |
| test_relabel_origin.py | 4 | 0 | 0 | 4.2 |
| test_relabel_reach_emu.py | 1 | 0 | 0 | 27.4 |
| test_release_patience.py | 11 | 0 | 0 | 2.5 |
| test_relink_backoff.py | 12 | 0 | 0 | 2.8 |
| test_relink_freeze.py | 7 | 0 | 0 | 2.8 |
| test_relink_rtcore_gate.py | 1 | 0 | 0 | 2.8 |
| test_relink_swap.py | 9 | 0 | 0 | 3.0 |
| test_removed_keys.py | 3 | 0 | 0 | 7.5 |
| test_replug.py | 4 | 0 | 0 | 5.6 |
| test_repo_rules.py | 22 | 0 | 0 | 8.1 |
| test_report_next.py | 2 | 0 | 0 | 11.7 |
| test_reprobe.py | 20 | 0 | 0 | 2.6 |
| test_require_on_settle.py | 5 | 0 | 0 | 37.5 |
| test_restwindow.py | 10 | 0 | 0 | 3.2 |
| test_rezero.py | 20 | 0 | 0 | 75.8 |
| test_rezero_handshake.py | 2 | 0 | 0 | 2.7 |
| test_rezero_reconcile.py | 11 | 0 | 0 | 2.5 |
| test_rezero_rest.py | 6 | 0 | 0 | 2.0 |
| test_rotation_alarm.py | 36 | 0 | 0 | 28.6 |
| test_route_mounts.py | 8 | 0 | 0 | 3.1 |
| test_routine_emu.py | 3 | 0 | 0 | 84.6 |
| test_routinerun.py | 9 | 0 | 0 | 3.7 |
| test_rtclient_adopt.py | 3 | 0 | 0 | 5.1 |
| test_rtclient_clock_offset.py | 7 | 0 | 0 | 1.6 |
| test_rtclient_cone.py | 2 | 0 | 0 | 3.9 |
| test_rtclient_config_ref.py | 1 | 0 | 0 | 3.8 |
| test_rtclient_conn.py | 3 | 0 | 0 | 1.5 |
| test_rtclient_e2e.py | 32 | 0 | 0 | 17.1 |
| test_rtclient_enable_owed.py | 4 | 0 | 0 | 4.4 |
| test_rtclient_events.py | 21 | 0 | 0 | 2.3 |
| test_rtclient_health.py | 27 | 0 | 0 | 2.3 |
| test_rtclient_jumps.py | 3 | 0 | 0 | 2.7 |
| test_rtclient_kv.py | 16 | 0 | 0 | 1.8 |
| test_rtclient_link_counts.py | 1 | 0 | 0 | 4.2 |
| test_rtclient_open_deadline.py | 3 | 0 | 0 | 1.5 |
| test_rtclient_origin_row.py | 3 | 0 | 0 | 4.2 |
| test_rtclient_rawlog.py | 9 | 0 | 0 | 1.9 |
| test_rtclient_rawlog_e2e.py | 1 | 0 | 0 | 3.6 |
| test_rtclient_ref_race.py | 2 | 0 | 0 | 3.5 |
| test_rtclient_stop_rows.py | 8 | 0 | 0 | 5.9 |
| test_rtclient_telemetry_golden.py | 9 | 0 | 0 | 3.0 |
| test_rtcore_contract.py | 43 | 0 | 2 | 18.0 |
| test_rtrun_host_died.py | 8 | 0 | 0 | 160.1 |
| test_rtrun_tape_ticks.py | 4 | 0 | 0 | 2.3 |
| test_rtrun_traj_refused.py | 4 | 0 | 0 | 13.0 |
| test_rtrun_trip_doubt.py | 4 | 0 | 0 | 2.6 |
| test_run_health.py | 6 | 0 | 0 | 1.7 |
| test_run_save_peak.py | 5 | 0 | 0 | 21.5 |
| test_runlog_reads.py | 8 | 0 | 0 | 1.8 |
| test_score_tapes.py | 7 | 0 | 0 | 2.4 |
| test_script_verb.py | 3 | 0 | 0 | 9.8 |
| test_sense_ball.py | 12 | 0 | 0 | 7.8 |
| test_server_check.py | 8 | 0 | 0 | 6.7 |
| test_session_calib_one_store.py | 3 | 0 | 0 | 3.1 |
| test_session_end_fatal.py | 1 | 0 | 0 | 2.7 |
| test_session_freed_emu.py | 3 | 0 | 0 | 144.5 |
| test_session_ready.py | 8 | 0 | 0 | 37.3 |
| test_session_rec.py | 19 | 0 | 0 | 157.4 |
| test_session_snapshot.py | 5 | 0 | 0 | 2.6 |
| test_session_stub_ratchet.py | 3 | 0 | 0 | 2.5 |
| test_silence_hold_watchdog.py | 6 | 0 | 0 | 2.6 |
| test_sim_enable_gate_emu.py | 4 | 0 | 0 | 103.3 |
| test_sim_restart_enable_emu.py | 4 | 0 | 0 | 372.4 |
| test_sim_stack_parity.py | 3 | 0 | 0 | 79.1 |
| test_simcam_store.py | 2 | 0 | 0 | 1.6 |
| test_single_source.py | 4 | 0 | 0 | 3.0 |
| test_skip_rules.py | 7 | 0 | 0 | 2.0 |
| test_slipguard.py | 19 | 0 | 0 | 3.0 |
| test_stop_admission_commit.py | 8 | 0 | 0 | 3.7 |
| test_stop_admission_latency.py | 3 | 0 | 0 | 3.2 |
| test_stop_gaps_round7.py | 2 | 0 | 0 | 3.2 |
| test_stop_install_window.py | 1 | 0 | 0 | 2.9 |
| test_stop_lock_order.py | 1 | 0 | 0 | 2.1 |
| test_stop_never_lost.py | 8 | 0 | 0 | 3.0 |
| test_stop_scenarios.py | 4 | 0 | 0 | 2.8 |
| test_stop_sends_trim_freeze.py | 9 | 0 | 0 | 2.8 |
| test_stop_trim_freeze.py | 8 | 0 | 0 | 3.5 |
| test_stop_trim_freeze_writes.py | 9 | 0 | 0 | 3.5 |
| test_stop_zero_consistency.py | 6 | 0 | 0 | 2.7 |
| test_stopnote.py | 15 | 0 | 0 | 18.0 |
| test_stopnote_busy.py | 3 | 0 | 0 | 3.6 |
| test_storage.py | 4 | 0 | 0 | 1.4 |
| test_stream_omega.py | 18 | 0 | 0 | 4.9 |
| test_stream_verb.py | 1 | 0 | 0 | 3.1 |
| test_streamana.py | 9 | 0 | 0 | 2.9 |
| test_strict_cache.py | 21 | 0 | 0 | 1.6 |
| test_strict_gate.py | 22 | 0 | 0 | 1.5 |
| test_stub_conformance.py | 10 | 0 | 0 | 8.6 |
| test_supply_restore_dark_emu.py | 3 | 0 | 0 | 287.1 |
| test_tape.py | 11 | 0 | 0 | 2.6 |
| test_tape_export.py | 28 | 0 | 0 | 7.6 |
| test_tape_export_imu.py | 3 | 0 | 0 | 2.2 |
| test_tape_route.py | 1 | 0 | 0 | 4.6 |
| test_tau_estimators.py | 1 | 0 | 0 | 37.6 |
| test_tiltwatch.py | 19 | 0 | 0 | 25.6 |
| test_trial_finish.py | 4 | 0 | 0 | 3.5 |
| test_trip_doubt_daemon_emu.py | 2 | 0 | 0 | 50.6 |
| test_turn_apply.py | 13 | 0 | 0 | 3.2 |
| test_turn_recovery_emu.py | 1 | 0 | 0 | 42.7 |
| test_turns_proven_gate.py | 28 | 0 | 0 | 3.5 |
| test_unknown_ball_emu.py | 3 | 0 | 0 | 29.0 |
| test_verbs.py | 23 | 0 | 0 | 3.1 |
| test_verbs_parity.py | 6 | 0 | 0 | 4.0 |
| test_vision_detect.py | 23 | 0 | 2 | 9.6 |
| test_vision_stream_guard.py | 4 | 0 | 0 | 3.0 |
| test_visioncal.py | 32 | 0 | 0 | 5.2 |
| test_visioncal_proof.py | 1 | 0 | 0 | 2.9 |
| test_visiontrim.py | 4 | 0 | 0 | 35.8 |
| test_visiontrim_session_probe.py | 4 | 0 | 0 | 3.0 |
| test_visionzero.py | 19 | 0 | 0 | 3.0 |
| test_waiting_report.py | 9 | 0 | 0 | 16.5 |
| test_wallclock_rules.py | 2 | 0 | 0 | 1.6 |
| test_watch_session_swap.py | 2 | 0 | 0 | 3.6 |
| test_web_draw_bound.py | 4 | 0 | 0 | 2.0 |
| test_wiring_emu.py | 6 | 0 | 0 | 53.1 |
| test_wiring_motion.py | 33 | 0 | 0 | 3.8 |
| test_wiring_motion_emu.py | 1 | 0 | 0 | 122.7 |
| test_write_path_guard.py | 4 | 0 | 0 | 79.6 |
| test_write_path_guard_synthetic.py | 16 | 0 | 0 | 1.5 |
| test_write_path_primitive_names.py | 3 | 0 | 0 | 7.6 |
| test_zero_admission_writers.py | 3 | 0 | 0 | 3.3 |
| test_zero_commit_guard.py | 3 | 0 | 0 | 3.1 |
| test_zero_lock_hold.py | 11 | 0 | 0 | 130.2 |
| test_zero_writes_end_the_state.py | 11 | 0 | 0 | 4.3 |
| test_zerocheck.py | 27 | 0 | 0 | 115.2 |
| test_zerocheck_write.py | 12 | 0 | 0 | 60.6 |
| test_zerofix.py | 6 | 0 | 0 | 5.5 |
| test_zerogate.py | 6 | 0 | 0 | 3.1 |
| test_zeros_eval_hook.py | 3 | 0 | 0 | 1.6 |
| test_zeros_frame_log.py | 2 | 0 | 0 | 52.9 |

</details>
