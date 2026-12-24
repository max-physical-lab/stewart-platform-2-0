DONE

Head of `cloud/move-job`: `014335393` (cut from `origin/move-job`, rebased onto `origin/main` `cffc29e08`). It is `4aa5252a1`, the commit of the first report, plus one
commit that changes only `tests/test_move_job_emu.py`.

## How to land it

`main` moved while this ran, and one test file conflicts: both sides added a test at the same place, and both stay. `tools/ship.sh` stops at a conflict, so rebase first.
These commands do it without a hand edit; I ran them against `main` at `f5337802e` and again at `d7f3df9d2`:

```bash
git switch cloud/move-job && git fetch origin
echo 'tests/test_rtrun_traj_refused.py merge=union' > /tmp/union.attr
git -c core.attributesFile=/tmp/union.attr rebase origin/main
sh tools/ship.sh
```

`ship.sh` then adds two blank lines to that file (the formatter). I did not run `ship.sh`: it opens a pull request.

**The rebased code was tested as a whole** (on `f5337802e`, scratch copy, not pushed): 506 affected files, 6057 passed, 8 failed, 6 skipped, 57 min. `tools/lint.sh` passed there
and on `d7f3df9d2`; the 6 commits between the two change only tools, their tests and `docs/workflow.md`. The 8 failures:

| Test | Why |
|---|---|
| `test_agentbench_coverage`, `test_client_runs`, `test_delivery_version`, `test_g474c_app` (2), `test_deploy_scripts` | the same six as below |
| `test_move_job_emu` test 4 | only because this container is root; passed with the file made immutable |
| `test_turns_away_from_home_emu` | unstable on `main` itself: Enable is refused "not while booting". Eight interleaved runs each: `main` alone 3 failed, rebased code 4 failed. Seen on `cffc29e08` too. Before that count the rebased code had failed 5 of 7 and `main` 0 of 3 (a fourth run was cut off), which is why I counted |

All times are UTC, 2026-12-24.

## What changed, per finding

Each test was written first and run on the code before its fix.

| Finding | Commit | Red on the old code | Green after the fix |
|---|---|---|---|
| 1. Move whose session is replaced stays `running` | `54f0f85b9` | `test_a_job_whose_session_was_swapped_out_ends_stale`, now through the real `demote`, without the hand-set line: `KeyError: 'outcome'`, the job was still `running` | `tests/test_move_jobs.py` 20 passed |
| 2. Release or `mode idle` while the intent is saved | `aaa0c2d5c` | stub: 2 failed, "installed past the command that ended it"; emulator: the Move was not refused within 30 s | stub 29 passed; emulator 3 passed: refused `not run: superseded by release` / `mode idle`, no trajectory sent |
| 3. `not_found` without saying the file was not read | `5ff9c45f5` | 2 failed: the message did not say that the file was not read | 25 passed |
| 4. Two guard tests red | `171e9c67a` | 2 failed, 10 passed | 13 passed |
| 5. The outcome does not say why | `78557cba9` | stub: 14 failed, 29 passed (13 without a `why`; the refused trajectory did not read `dropped`); 3 more marks (bench hold let go, recalibration, trial) failed; emulator: `short` for a trajectory the daemon refused, no `why` after motor power off | stub 43 passed and the 3 marks passed; emulator 2 passed: `dropped` with `trajectory_refused: ...`; `guard trip: ...`; `motor power off` |
| 7. A row lost by one failed write | `55174c622` | both parts of 7 together: 5 failed, 39 passed. Here: the unsaved row was never written again | 58 passed (both parts, with four related files) |
| 7. Outcomes lost at an orderly shutdown | `dc9ebdef6` | stubs: only `intent` on disk after the shutdown; a real hub process ended by TERM in mid-Move: the same (1 failed) | the same 58; hub process 1 passed: `outcome` on disk after TERM, `ended` with the reason after the restart |
| 9. One bad byte hides all history | `3cbfdac0b` | 1 failed: the bad line hid every other row | passed (its test; the two of finding 3 were still red) |
| 10. Client drops the refused job's id | `726bcde00` | `'Refused' object has no attribute 'job'` | 3 passed |
| 10. `docs/architecture.md`, comment on `LIST_N` | `67ad380d5` | no test (text) | - |

`4aa5252a1` gives six existing stub sessions a host with a mode. Finding 5 reads the mode where a power verb, a bench hold or a drive ends a Move, and
those stubs had none. At `78557cba9` alone, 8 tests in `test_enable_after_stop`, `test_lastpose_rest`, `test_leasing`, `test_power_verb` and
`test_stop_admission_latency` are therefore red; they are green from `4aa5252a1` on. I did not rewrite the pushed commit.

Findings 6 and 8 are untouched, as asked.

## What I decided, and why

- **1:** a replaced session's Move ends `stale` without reading the dead session's clock or taking its lock, so the row has no `run_t`. The current session is read
  after the list of open jobs: read before it, a Move placed meanwhile on a new session would look replaced.
- **2:** the check is in `realmove._install`, right before `drive`. A Release that arrives in the instant after it behaves like one that arrives just after the
  install: it runs next and ends the Move. `realscripts.start` (scripts, not Moves) has the same small gap from before this branch; I left it.
- **3:** the refusal code stays `not_found`; the message adds that the rows of earlier hub runs were not read, and why.
- **4:** both entries belong. `job` needs no lease, power state or device, and only reads the journal. `_install` is the only caller of `drive` in `realmove`, called only by
  `start`, after the gate and the certification.
- **5:** the reason is put on the Move just before it is replaced or held (`basicmodes.cut`), because the watchdog's later pass can no longer know it. Order:
  the daemon's own word, then the command, then the hold's reason. A Move that ran its length has no `why`. A park's own end reads `power release`. A Stop is
  still told by `stopped: true`. The `why` is in the job's evidence row; I did not add it to the top level of the record.
- **5:** the pages' `moved` frame is still not sent for a trajectory the daemon refused (as before this branch). Only the journal was in scope.
- **7:** a Move cut by the shutdown is `stale`, not `short`: the plate is not read again after the session is closed. The jobs are ended after the drives
  were told stop, so the journal can never delay that. The wait is at most 2 s (`CLOSE_WAIT_S`); launchd kills at 60 s. If the disk does not answer, the
  shutdown goes on and logs `job_rows_unsaved`.
- **7:** a Move whose intent was saved but which was never installed ends `not_sent` at the shutdown.
- **7:** a line that reached the file before its fsync failed is written again, and the reader counts the same row once.
- `uv run --extra dev` does not work in this repository (`dev` is a dependency group, installed by default). I ran `uv run pytest`.

## Tests at `4aa5252a1`

`uv run python -m source.affected origin/main..HEAD --depth 2` names 504 files, nearly the whole suite. All of them ran at `4aa5252a1`; the full list is at the end.

| | passed | failed | skipped |
|---|---|---|---|
| All 504 files, without the wall-time tests (`-m "not timing"`) | 6026 | 12 | 6 |
| Their 12 wall-time tests (`-m timing`), alone on the machine | 10 | 2 | 0 |

I found no failure that comes from the changes in this report. Each of the 14:

| Test | Why it fails | Checked how |
|---|---|---|
| `test_agentbench_coverage` (1), `test_client_runs` (1), `test_delivery_version` (1) | on your list | same failure at the merge base |
| `test_deploy_scripts` (1) | on your list: no `zsh` | - |
| `test_emu_stall` (1) | on your list: a timing check (3.4 s, allowed 2.0 s) | - |
| `test_g474c_app` (2) | no stored reference for this platform | same failure at the merge base |
| `test_real_stream_wall_emu` (1) | unstable here: a wait of 60 s runs out before the stream has moved | merge base failed 2 of 3 runs, head 2 of 4, in the same line. `a5fa34434`, now on `main`, fixes this test |
| `test_playground_emu` (1) | unstable under load | in the batch it ran out of time at the first Enable. I did not see that form again in 14 more finished runs of the head and 15 of the merge base, and the change does not touch Enable. With six at a time, 1 of 9 at the head and 2 of 9 at the merge base failed on "the machine moved while it was certified". One more head run was cut off at 100 s without a result |
| `test_recalibrate` (1) | load: 3 calls counted, 2 expected | passed again at the head and at the merge base |
| `test_move_job_emu` test 4 (1) | this container runs as root, and root can write a read-only file | passed with the file made immutable (`chattr +i`): Move refused, nothing sent, Stop works |
| `test_move_job_emu` test 2 (1) | unstable, and it comes with `move-job`; fixed since (below) | `move-job` as received, rebased: 1 of 4 failed; head: 1 of 4 failed when run again |
| wall-time: `test_real_emu` (1), `test_routine_emu` (1) | this machine does not keep 800 Hz (71 to 175 late ticks in 4 s); the second needs every tick on time, so probably the same reason | same failures at the merge base |

**Acceptance test 2 is fixed in `014335393`.** It waited for a frame that offers Enable and sent it once, but the plate still settles then and the machine can answer "the platform
is moving". It now asks again on that one refusal, as `tests/test_real_client.py` does; any other refusal still fails at once, and what it asserts is unchanged. Checked with a stand-in
that refuses twice: the old test gave up at the first refusal, the new one got through. On the emulator it passed 3 of 3, all with the machine loaded.

- `sh tools/lint.sh`: every step passed. `ruff check` and `ruff format --check`: clean. `tools/test_weaken_check.py`: clean.
- `cargo test --release -p sp2-core`: passed (30 s). This branch changes no Rust.
- Ten small deliberate breakages of the new lines (no check of the cancelled Move, no wait at the shutdown, reason not passed, and so on): the tests caught all ten.

## Measurements

| | UTC |
|---|---|
| Machine up / work started | 12:06:15 / 12:06:22 |
| Repository usable (it was already cloned; `git fetch --unshallow` and the three branches) | 12:06:39 |
| First Python test passed | 12:08:47 |
| First Rust tests passed (`cargo test --release -p sp2-core`) | 12:08:51 to 12:09:21 |
| Built files judged fresh | 12:12:19 |
| First emulator run, the deliberate red one (2 passed, 1 failed; 167.7 s with the first compile, 43.9 s for the green run after it) | 12:16:35 to 12:19:27 |
| First push, findings 1 and 2 | 12:21:06 |
| Last commit pushed | about 12:52 |
| First report finished | 14:02:45 |
| Second part (acceptance test 2, the rebase, the second full run) | 15:48:35 to 16:59 |

**Commands that got there**

1. `git fetch --unshallow origin`, then the branches.
2. `npm run bootstrap`: 31 s. Python and Node packages installed, but it ended with an error: the published build archive is stale by one file
   (`web/assets/delivery.json`).
3. The same archive unpacked by hand into `web/assets` and `cad/out` (checksum verified), `uv run python -m host.session.delivery` to make that one file again,
   `uv run python -m source.assetsfresh` to check: about 4 min, most of it that one file.
4. `sh deploy/build-rtcore.sh`: 18 s. The Rust toolchain installed itself.

**Machine:** 4 CPUs (Xeon 2.1 GHz), 15 GB memory, no swap, 60 GB free disk at the start, 55 GB at the end. Linux x86_64, Python 3.13.18, Node 22.24.0.

| Batch | Workers | Wall time |
|---|---|---|
| 384 files without emulator, one batch | 4 | 17 min 31 s (12:51:56 to 13:09:27) |
| 120 emulator and hub files, one test run each, split in four | 1 at 13:07:46, 2 from 13:09:27, 4 from 13:12:32 | 33 min 14 s (13:07:46 to 13:41:00) |
| 10 files with wall-time tests | 1 | 2 min 21 s |
| Both batches, start to end | up to 4 | 49 min 4 s |
| `sh tools/lint.sh`, alone | its own | 81 s |

Four hub tests at a time use this machine fully, and that is where most of the unstable failures above appeared. The comparison runs overlapped the end of the emulator batch and added load.
Two emulator processes used only 40 % of the processors, so I went to four after five minutes.

**What could not run here, and why**

- `zsh` is missing: part of `test_deploy_scripts`.
- `zstd` is missing: one test of `test_felix_job` failed in an early run at finding 5. Two of `test_felix_recover` failed there too; I did not look for the reason. The branch
  reaches neither file.
- The two `test_g474c_app` tests have no stored reference for this processor and maths library.
- No job manager, no second machine over ssh, no macOS: the tests that need them skip themselves.
- `gh release view` is refused here; `gh api` works and was enough to fetch the build archive.

## What I did not check

- Nothing ran on the real machine or on macOS. The disk timings behind the 2 s bound are the ones already in the code, not mine.
- I did not run the whole suite at the merge base, only the files that failed. The wall-time tests did not run again on the rebased code.
- A power loss right after a row is written (macOS `fsync`), and the other points of finding 10 that you did not list.
- A Move that a script or a trial replaced is tested with stand-ins, not on the emulator.

## Every test file at `4aa5252a1`

| File | passed | failed | skipped |
|---|---|---|---|
| `test_1559_enable_motion.py` | 7 | 0 | 0 |
| `test_accel_check.py` | 6 | 0 | 0 |
| `test_admission.py` | 3 | 0 | 0 |
| `test_affected.py` | 17 | 0 | 0 |
| `test_agentbench_coverage.py` | 2 | **1** | 0 |
| `test_agentbench_rules.py` | 27 | 0 | 0 |
| `test_applied.py` | 12 | 0 | 0 |
| `test_arrays.py` | 11 | 0 | 1 |
| `test_assets_fresh.py` | 30 | 0 | 0 |
| `test_assets_pair.py` | 11 | 0 | 0 |
| `test_autorecord.py` | 16 | 0 | 0 |
| `test_balance_control.py` | 7 | 0 | 0 |
| `test_balance_envelope.py` | 5 | 0 | 0 |
| `test_balance_plant.py` | 18 | 0 | 0 |
| `test_balance_score_emu.py` | 2 | 0 | 0 |
| `test_balance_stamp.py` | 2 | 0 | 0 |
| `test_balance_start.py` | 10 | 0 | 0 |
| `test_balance_target.py` | 4 | 0 | 0 |
| `test_ball_lag.py` | 6 | 0 | 0 |
| `test_ball_score.py` | 13 | 0 | 0 |
| `test_ballrun.py` | 8 | 0 | 0 |
| `test_batch_parity.py` | 1 | 0 | 0 |
| `test_boardstate.py` | 33 | 0 | 0 |
| `test_boardstore.py` | 7 | 0 | 0 |
| `test_brake_emu.py` | 2 | 0 | 0 |
| `test_brake_jump.py` | 4 | 0 | 0 |
| `test_build_version.py` | 3 | 0 | 0 |
| `test_cal_provenance.py` | 4 | 0 | 0 |
| `test_caladopt.py` | 7 | 0 | 0 |
| `test_calcli_writes.py` | 22 | 0 | 0 |
| `test_calgeom.py` | 4 | 0 | 0 |
| `test_calgeom_gate.py` | 5 | 0 | 0 |
| `test_calib.py` | 29 | 0 | 0 |
| `test_caljobs_stop_real_child.py` | 1 | 0 | 0 |
| `test_calmarks.py` | 4 | 0 | 0 |
| `test_calnext.py` | 7 | 0 | 0 |
| `test_calrecord.py` | 18 | 0 | 0 |
| `test_calrecord_emu.py` | 2 | 0 | 0 |
| `test_calrecord_marks_emu.py` | 1 | 0 | 0 |
| `test_calrun_step.py` | 3 | 0 | 0 |
| `test_calstatus_applied.py` | 4 | 0 | 0 |
| `test_calstatus_missing.py` | 7 | 0 | 0 |
| `test_calstore.py` (wall-time: 1 passed, 0 failed) | 16 | 0 | 0 |
| `test_caltrim.py` | 7 | 0 | 0 |
| `test_caltrim_snapshot.py` (wall-time: 1 passed, 0 failed) | 1 | 0 | 0 |
| `test_caltrim_stale_snapshot.py` | 1 | 0 | 0 |
| `test_calverbs_pure.py` | 16 | 0 | 0 |
| `test_calwrites.py` | 4 | 0 | 0 |
| `test_camd_lazy.py` (wall-time: 1 passed, 0 failed) | 10 | 0 | 0 |
| `test_camera_authority.py` | 8 | 0 | 0 |
| `test_camera_authority_ws.py` | 1 | 0 | 0 |
| `test_camera_hold.py` | 14 | 0 | 0 |
| `test_camtape.py` | 10 | 0 | 0 |
| `test_catalog.py` | 1 | 0 | 0 |
| `test_certify_ceiling.py` | 11 | 0 | 0 |
| `test_certify_limit.py` | 1 | 0 | 0 |
| `test_certify_warm.py` | 4 | 0 | 0 |
| `test_certify_watch.py` | 16 | 0 | 0 |
| `test_cite_guard_docs.py` | 5 | 0 | 0 |
| `test_clearstamp.py` | 5 | 0 | 0 |
| `test_cli_options_listed.py` | 98 | 0 | 0 |
| `test_client_argtypes.py` | 22 | 0 | 0 |
| `test_client_asks.py` | 16 | 0 | 0 |
| `test_client_brief.py` | 7 | 0 | 0 |
| `test_client_digest.py` | 42 | 0 | 0 |
| `test_client_envelope.py` | 2 | 0 | 0 |
| `test_client_hello.py` | 2 | 0 | 0 |
| `test_client_hub.py` | 20 | 0 | 0 |
| `test_client_ladder.py` | 1 | 0 | 0 |
| `test_client_lease.py` | 6 | 0 | 0 |
| `test_client_power_wait.py` | 7 | 0 | 0 |
| `test_client_prediction.py` | 9 | 0 | 0 |
| `test_client_rest.py` | 9 | 0 | 0 |
| `test_client_runs.py` | 12 | **1** | 0 |
| `test_client_stir.py` | 3 | 0 | 0 |
| `test_client_stop_result.py` | 3 | 0 | 0 |
| `test_client_verbs.py` | 2 | 0 | 0 |
| `test_clock_latency.py` | 7 | 0 | 0 |
| `test_clock_model.py` | 9 | 0 | 0 |
| `test_cmachine.py` | 6 | 0 | 0 |
| `test_cmachine_enable_emu.py` | 7 | 0 | 0 |
| `test_complexity_cache.py` | 2 | 0 | 0 |
| `test_config_ref_reboot_emu.py` | 2 | 0 | 0 |
| `test_config_reference.py` | 3 | 0 | 0 |
| `test_consistency.py` | 4 | 0 | 0 |
| `test_continuity.py` | 48 | 0 | 0 |
| `test_continuity_emu.py` | 5 | 0 | 0 |
| `test_continuity_slowboot_emu.py` | 1 | 0 | 0 |
| `test_crank_install_choke.py` | 1 | 0 | 0 |
| `test_crank_trim_freeze.py` | 1 | 0 | 0 |
| `test_crashreport.py` | 32 | 0 | 0 |
| `test_current_trial.py` | 11 | 0 | 0 |
| `test_current_trial_hub.py` | 1 | 0 | 0 |
| `test_currentsweep.py` | 22 | 0 | 0 |
| `test_daemon_dropped.py` | 10 | 0 | 0 |
| `test_data_verbs_free.py` | 12 | 0 | 0 |
| `test_decomp.py` | 3 | 0 | 0 |
| `test_delivery_cache.py` | 3 | 0 | 0 |
| `test_delivery_version.py` | 1 | **1** | 0 |
| `test_deploy_gate.py` | 32 | 0 | 0 |
| `test_deploy_info.py` | 29 | 0 | 0 |
| `test_deploy_scripts.py` | 20 | **1** | 1 |
| `test_drive_gate.py` | 13 | 0 | 0 |
| `test_drive_label.py` | 3 | 0 | 0 |
| `test_drive_needs_machine_on.py` | 4 | 0 | 0 |
| `test_durable.py` | 14 | 0 | 0 |
| `test_e5rec.py` | 1 | 0 | 0 |
| `test_emu_hang.py` | 2 | 0 | 0 |
| `test_emu_homing_turns.py` | 5 | 0 | 0 |
| `test_emu_marks_e2e.py` | 1 | 0 | 0 |
| `test_emu_relabel.py` | 3 | 0 | 0 |
| `test_emu_stall.py` | 1 | **1** | 0 |
| `test_emu_state_dir.py` | 2 | 0 | 0 |
| `test_emu_usb_ring.py` | 3 | 0 | 0 |
| `test_emurate.py` | 14 | 0 | 0 |
| `test_emureset.py` | 4 | 0 | 0 |
| `test_emutime.py` | 4 | 0 | 0 |
| `test_emuworld.py` | 6 | 0 | 0 |
| `test_enable_admission_epoch.py` | 1 | 0 | 0 |
| `test_enable_after_stop.py` | 3 | 0 | 0 |
| `test_enable_barrier.py` | 4 | 0 | 0 |
| `test_enable_on_fault_text.py` | 2 | 0 | 0 |
| `test_entrypoints.py` | 5 | 0 | 0 |
| `test_envelope_contract.py` | 2 | 0 | 0 |
| `test_envvars.py` | 5 | 0 | 0 |
| `test_espaux.py` | 11 | 0 | 0 |
| `test_espota.py` | 11 | 0 | 0 |
| `test_estimate.py` | 47 | 0 | 0 |
| `test_eventlog_writer.py` | 7 | 0 | 0 |
| `test_fake_names.py` | 4 | 0 | 0 |
| `test_fan.py` | 4 | 0 | 0 |
| `test_fault_matrix_emu.py` | 13 | 0 | 0 |
| `test_fault_pairs_emu.py` | 3 | 0 | 0 |
| `test_float_env.py` | 3 | 0 | 0 |
| `test_follow_check_parity.py` | 2 | 0 | 0 |
| `test_follow_verb_path.py` | 2 | 0 | 0 |
| `test_follow_window.py` | 7 | 0 | 0 |
| `test_frame_builders.py` | 3 | 0 | 0 |
| `test_fw_flash_settle.py` | 23 | 0 | 0 |
| `test_fw_pin_fail_closed.py` | 4 | 0 | 0 |
| `test_fw_pins.py` | 18 | 0 | 0 |
| `test_fwirq.py` | 11 | 0 | 0 |
| `test_g474c_app.py` | 21 | **2** | 0 |
| `test_g474c_origin.py` | 1 | 0 | 0 |
| `test_g474c_real.py` | 5 | 0 | 0 |
| `test_g474c_wire.py` | 61 | 0 | 0 |
| `test_gate_rows.py` | 17 | 0 | 0 |
| `test_getattr_ratchet.py` | 1 | 0 | 0 |
| `test_go_clock.py` | 2 | 0 | 0 |
| `test_gyro_alarm_emu.py` | 3 | 0 | 0 |
| `test_handler_registry.py` | 11 | 0 | 0 |
| `test_hello_rows.py` | 4 | 0 | 0 |
| `test_hold_finish_thread.py` (wall-time: 1 passed, 0 failed) | 1 | 0 | 0 |
| `test_hold_hub.py` | 4 | 0 | 0 |
| `test_hold_scope.py` | 5 | 0 | 0 |
| `test_holding.py` | 9 | 0 | 0 |
| `test_home_rate_bound.py` | 17 | 0 | 0 |
| `test_home_sends_end_with_the_state.py` | 4 | 0 | 0 |
| `test_homing_emu.py` | 6 | 0 | 0 |
| `test_host.py` | 8 | 0 | 0 |
| `test_host_access.py` | 9 | 0 | 0 |
| `test_host_camera_seed.py` | 15 | 0 | 0 |
| `test_host_chatter.py` | 1 | 0 | 0 |
| `test_host_cut_motion.py` | 3 | 0 | 0 |
| `test_host_disturb.py` | 13 | 0 | 0 |
| `test_host_fk.py` | 10 | 0 | 0 |
| `test_host_inspect.py` | 10 | 0 | 0 |
| `test_host_joints.py` | 10 | 0 | 0 |
| `test_host_lost.py` | 2 | 0 | 0 |
| `test_host_server.py` | 3 | 0 | 0 |
| `test_host_shutdown.py` | 3 | 0 | 0 |
| `test_host_simulate.py` | 4 | 0 | 0 |
| `test_host_switch.py` | 8 | 0 | 0 |
| `test_host_trim.py` | 4 | 0 | 0 |
| `test_host_worker.py` | 30 | 0 | 0 |
| `test_hub_startup_heavy_imports.py` | 2 | 0 | 0 |
| `test_hwc_mount.py` | 1 | 0 | 0 |
| `test_ident_board.py` | 6 | 0 | 0 |
| `test_ident_boardcal.py` | 9 | 0 | 0 |
| `test_ident_bringup.py` | 13 | 0 | 0 |
| `test_ident_extrinsics.py` | 9 | 0 | 0 |
| `test_ident_from_tape.py` | 5 | 0 | 0 |
| `test_ident_homing.py` | 5 | 0 | 0 |
| `test_ident_hostcalib.py` | 10 | 0 | 0 |
| `test_ident_reads.py` | 13 | 0 | 0 |
| `test_ident_sim.py` | 6 | 0 | 0 |
| `test_ident_suite.py` | 4 | 0 | 0 |
| `test_ident_turns.py` | 4 | 0 | 0 |
| `test_ident_validate.py` | 2 | 0 | 1 |
| `test_idlepark.py` | 34 | 0 | 0 |
| `test_import_cycles.py` | 2 | 0 | 0 |
| `test_imports.py` | 735 | 0 | 0 |
| `test_imu_freshness.py` | 5 | 0 | 0 |
| `test_imu_stream.py` (wall-time: 1 passed, 0 failed) | 9 | 0 | 0 |
| `test_imu_stream_refusal.py` | 3 | 0 | 0 |
| `test_imu_stream_share.py` | 65 | 0 | 0 |
| `test_imuana.py` | 2 | 0 | 0 |
| `test_imucal.py` | 5 | 0 | 0 |
| `test_imudyn.py` | 11 | 0 | 0 |
| `test_imuid.py` | 12 | 0 | 0 |
| `test_imurec_hops.py` | 3 | 0 | 0 |
| `test_imurec_speed.py` | 11 | 0 | 0 |
| `test_imurec_store.py` | 1 | 0 | 0 |
| `test_imurec_tap.py` | 1 | 0 | 0 |
| `test_imurec_wide.py` | 4 | 0 | 0 |
| `test_imurest.py` | 3 | 0 | 0 |
| `test_imutape.py` | 3 | 0 | 0 |
| `test_inbox_age.py` | 10 | 0 | 0 |
| `test_jitcache.py` | 7 | 0 | 0 |
| `test_jitcache_guard.py` | 3 | 0 | 0 |
| `test_job_stop_reports.py` | 4 | 0 | 0 |
| `test_job_stopped_contract.py` | 7 | 0 | 0 |
| `test_jobdesk_guard.py` | 3 | 0 | 0 |
| `test_jsonlog.py` | 5 | 0 | 0 |
| `test_judge_lazy.py` | 2 | 0 | 0 |
| `test_keeper_stop.py` | 1 | 0 | 0 |
| `test_keeper_winddown.py` | 4 | 0 | 0 |
| `test_kept.py` | 8 | 0 | 0 |
| `test_ladder.py` | 14 | 0 | 0 |
| `test_ladder_overrun.py` | 5 | 0 | 0 |
| `test_lamp_restore.py` | 8 | 0 | 0 |
| `test_lampcurve.py` | 10 | 0 | 0 |
| `test_landed_guard.py` | 3 | 0 | 0 |
| `test_lane_place.py` | 21 | 0 | 0 |
| `test_lash.py` | 4 | 0 | 0 |
| `test_lastpose_keeper.py` | 5 | 0 | 0 |
| `test_lastpose_rest.py` | 10 | 0 | 0 |
| `test_lazy_imports.py` | 1 | 0 | 0 |
| `test_leasing.py` | 10 | 0 | 0 |
| `test_legmap_pose.py` | 4 | 0 | 0 |
| `test_legs_retired.py` | 5 | 0 | 0 |
| `test_level.py` | 2 | 0 | 0 |
| `test_light.py` | 4 | 0 | 0 |
| `test_linkwatch.py` | 12 | 0 | 0 |
| `test_livestate.py` | 16 | 0 | 0 |
| `test_loopstats_and_die.py` | 1 | 0 | 0 |
| `test_machine_link_states.py` | 6 | 0 | 0 |
| `test_machine_view.py` | 2 | 0 | 0 |
| `test_machsel_rig.py` | 2 | 0 | 0 |
| `test_mcaptape.py` | 5 | 0 | 0 |
| `test_mjb.py` | 12 | 0 | 0 |
| `test_mode_frame.py` | 3 | 0 | 0 |
| `test_modectx.py` | 7 | 0 | 0 |
| `test_modegate.py` | 21 | 0 | 0 |
| `test_modegate_reads.py` | 7 | 0 | 0 |
| `test_modereg.py` | 8 | 0 | 0 |
| `test_motionprobe.py` | 12 | 0 | 0 |
| `test_motor_supply_emu.py` | 15 | 0 | 0 |
| `test_move_end_verdict.py` | 5 | 0 | 0 |
| `test_move_job_control_emu.py` | 1 | 0 | 0 |
| `test_move_job_emu.py` | 6 | **2** | 0 |
| `test_move_jobs.py` | 44 | 0 | 0 |
| `test_move_jobs_emu.py` | 5 | 0 | 0 |
| `test_move_settle.py` | 7 | 0 | 0 |
| `test_move_speed.py` | 1 | 0 | 0 |
| `test_move_verdict.py` | 1 | 0 | 0 |
| `test_one_implementation.py` | 95 | 0 | 0 |
| `test_owner.py` | 4 | 0 | 0 |
| `test_page_contract.py` | 20 | 0 | 0 |
| `test_page_schema_driver.py` | 4 | 0 | 0 |
| `test_park_fault.py` | 3 | 0 | 0 |
| `test_park_hub.py` | 2 | 0 | 0 |
| `test_paths.py` | 23 | 0 | 0 |
| `test_pins.py` | 4 | 0 | 0 |
| `test_pitch.py` | 51 | 0 | 0 |
| `test_plan_accel.py` | 8 | 0 | 0 |
| `test_platform_enable_command_path.py` | 2 | 0 | 0 |
| `test_platform_stop_lock.py` | 2 | 0 | 0 |
| `test_platform_zero_stop.py` | 3 | 0 | 0 |
| `test_playframe.py` | 11 | 0 | 0 |
| `test_playground_emu.py` | 1 | **1** | 0 |
| `test_power_dispatch.py` | 6 | 0 | 0 |
| `test_power_states.py` | 3 | 0 | 0 |
| `test_power_verb.py` | 7 | 0 | 0 |
| `test_powerrules.py` | 31 | 0 | 0 |
| `test_powerview.py` | 4 | 0 | 0 |
| `test_private_reach_ratchet.py` | 1 | 0 | 0 |
| `test_provenance.py` | 14 | 0 | 0 |
| `test_provenance_keys.py` | 6 | 0 | 0 |
| `test_publish_delivery.py` | 9 | 0 | 0 |
| `test_r_hold_all_writers.py` | 6 | 0 | 0 |
| `test_rawlog_golden.py` | 3 | 0 | 1 |
| `test_read_path_emu.py` | 2 | 0 | 0 |
| `test_readiness_push.py` | 12 | 0 | 0 |
| `test_readiness_push_faults.py` | 23 | 0 | 0 |
| `test_reading.py` | 1 | 0 | 0 |
| `test_real_camera_fault_emu.py` | 3 | 0 | 0 |
| `test_real_client.py` | 6 | 0 | 0 |
| `test_real_companions.py` | 2 | 0 | 0 |
| `test_real_emu.py` (wall-time: 1 passed, 1 failed) | 2 | 0 | 0 |
| `test_real_enable_emu.py` | 2 | 0 | 0 |
| `test_real_hub_routes.py` | 2 | 0 | 0 |
| `test_real_live.py` | 6 | 0 | 0 |
| `test_real_modes_emu.py` | 8 | 0 | 0 |
| `test_real_move.py` | 5 | 0 | 0 |
| `test_real_no_sim_imports.py` | 2 | 0 | 0 |
| `test_real_path_characterization.py` | 4 | 0 | 0 |
| `test_real_raw_log_required.py` | 2 | 0 | 0 |
| `test_real_safety.py` | 10 | 0 | 0 |
| `test_real_scripts.py` | 9 | 0 | 0 |
| `test_real_server.py` | 2 | 0 | 0 |
| `test_real_signals.py` | 3 | 0 | 0 |
| `test_real_start_runner.py` | 4 | 0 | 0 |
| `test_real_stop_batch.py` | 13 | 0 | 0 |
| `test_real_stop_epoch.py` | 12 | 0 | 0 |
| `test_real_stop_modes.py` | 15 | 0 | 0 |
| `test_real_stream.py` | 11 | 0 | 0 |
| `test_real_stream_wall_emu.py` | 0 | **1** | 0 |
| `test_realbuild_companions.py` | 5 | 0 | 0 |
| `test_realbuild_judge.py` | 4 | 0 | 0 |
| `test_realbuild_notready.py` | 2 | 0 | 0 |
| `test_realdiag_emu.py` | 2 | 0 | 0 |
| `test_realframe_mode.py` | 2 | 0 | 0 |
| `test_realmodes.py` | 10 | 0 | 0 |
| `test_realmodes_plan.py` | 11 | 0 | 0 |
| `test_realpowerup.py` | 26 | 0 | 0 |
| `test_realpowerup_emu.py` (wall-time: 3 passed, 0 failed) | 0 | 0 | 0 |
| `test_realrecord_attach.py` | 2 | 0 | 0 |
| `test_realrecord_short.py` | 7 | 0 | 0 |
| `test_realroutines.py` | 16 | 0 | 0 |
| `test_realsensor.py` | 7 | 0 | 0 |
| `test_realsession_lifecycle.py` | 12 | 0 | 0 |
| `test_realsession_safety.py` | 2 | 0 | 0 |
| `test_realturn.py` | 36 | 0 | 0 |
| `test_realturn_emu.py` | 11 | 0 | 0 |
| `test_realturn_nocam_emu.py` | 5 | 0 | 0 |
| `test_realtwin.py` | 5 | 0 | 0 |
| `test_realwall.py` | 6 | 0 | 0 |
| `test_realws_loaded.py` | 1 | 0 | 0 |
| `test_realws_next_msg.py` | 5 | 0 | 0 |
| `test_recalibrate.py` | 29 | **1** | 0 |
| `test_recdrive.py` | 10 | 0 | 0 |
| `test_reconcile_board_crc.py` | 3 | 0 | 0 |
| `test_record_aux.py` | 6 | 0 | 0 |
| `test_record_run.py` | 10 | 0 | 0 |
| `test_recorder_columns.py` | 3 | 0 | 0 |
| `test_recovery_coverage.py` | 18 | 0 | 0 |
| `test_recovery_forward.py` | 5 | 0 | 0 |
| `test_recovery_replan.py` | 4 | 0 | 0 |
| `test_recovery_watch.py` | 1 | 0 | 0 |
| `test_refusal_fixture.py` | 46 | 0 | 0 |
| `test_regression_test_check.py` | 11 | 0 | 0 |
| `test_relabel_origin.py` | 4 | 0 | 0 |
| `test_relabel_reach_emu.py` | 1 | 0 | 0 |
| `test_release_patience.py` | 11 | 0 | 0 |
| `test_relink_backoff.py` | 12 | 0 | 0 |
| `test_relink_freeze.py` | 7 | 0 | 0 |
| `test_relink_rtcore_gate.py` | 1 | 0 | 0 |
| `test_relink_swap.py` | 9 | 0 | 0 |
| `test_removed_keys.py` | 3 | 0 | 0 |
| `test_replug.py` | 4 | 0 | 0 |
| `test_repo_rules.py` | 22 | 0 | 0 |
| `test_report_next.py` | 2 | 0 | 0 |
| `test_reprobe.py` | 20 | 0 | 0 |
| `test_require_on_settle.py` | 5 | 0 | 0 |
| `test_restwindow.py` | 10 | 0 | 0 |
| `test_rezero.py` | 20 | 0 | 0 |
| `test_rezero_handshake.py` | 2 | 0 | 0 |
| `test_rezero_reconcile.py` | 11 | 0 | 0 |
| `test_rezero_rest.py` | 6 | 0 | 0 |
| `test_rezero_settle.py` | 1 | 0 | 0 |
| `test_rezero_still.py` | 3 | 0 | 0 |
| `test_rig.py` | 20 | 0 | 0 |
| `test_rig_physics.py` | 23 | 0 | 0 |
| `test_rotation_alarm.py` | 36 | 0 | 0 |
| `test_route_mounts.py` | 8 | 0 | 0 |
| `test_routine_compiled.py` | 16 | 0 | 0 |
| `test_routine_emu.py` (wall-time: 0 passed, 1 failed) | 3 | 0 | 0 |
| `test_routine_generators.py` | 42 | 0 | 0 |
| `test_routine_generators_signals.py` | 8 | 0 | 0 |
| `test_routine_model.py` | 16 | 0 | 0 |
| `test_routine_predict.py` | 3 | 0 | 0 |
| `test_routine_store.py` | 26 | 0 | 0 |
| `test_routinebook.py` | 6 | 0 | 0 |
| `test_routinerun.py` | 9 | 0 | 0 |
| `test_rtclient_adopt.py` | 3 | 0 | 0 |
| `test_rtclient_clock_offset.py` | 6 | 0 | 0 |
| `test_rtclient_config_ref.py` | 1 | 0 | 0 |
| `test_rtclient_conn.py` | 3 | 0 | 0 |
| `test_rtclient_e2e.py` | 33 | 0 | 0 |
| `test_rtclient_enable_owed.py` | 4 | 0 | 0 |
| `test_rtclient_events.py` | 21 | 0 | 0 |
| `test_rtclient_health.py` | 27 | 0 | 0 |
| `test_rtclient_jumps.py` | 3 | 0 | 0 |
| `test_rtclient_kv.py` | 16 | 0 | 0 |
| `test_rtclient_link_counts.py` | 1 | 0 | 0 |
| `test_rtclient_origin_row.py` | 3 | 0 | 0 |
| `test_rtclient_rawlog.py` | 9 | 0 | 0 |
| `test_rtclient_rawlog_e2e.py` | 1 | 0 | 0 |
| `test_rtclient_ref_race.py` | 2 | 0 | 0 |
| `test_rtclient_stop_rows.py` | 8 | 0 | 0 |
| `test_rtclient_telemetry_golden.py` | 7 | 0 | 0 |
| `test_rtcore_contract.py` | 43 | 0 | 2 |
| `test_rtrun_host_died.py` | 8 | 0 | 0 |
| `test_rtrun_tape_ticks.py` | 4 | 0 | 0 |
| `test_rtrun_traj_refused.py` | 4 | 0 | 0 |
| `test_rtrun_trip_doubt.py` | 4 | 0 | 0 |
| `test_run_fault_emu.py` | 2 | 0 | 0 |
| `test_run_health.py` | 6 | 0 | 0 |
| `test_run_save_peak.py` | 5 | 0 | 0 |
| `test_runname.py` | 5 | 0 | 0 |
| `test_sag_settled.py` | 1 | 0 | 0 |
| `test_script_verb.py` | 3 | 0 | 0 |
| `test_scriptmath.py` | 7 | 0 | 0 |
| `test_sense_ball.py` | 12 | 0 | 0 |
| `test_sense_emu.py` | 1 | 0 | 0 |
| `test_serial_claim.py` | 21 | 0 | 0 |
| `test_server_check.py` | 8 | 0 | 0 |
| `test_session_calib_one_store.py` | 3 | 0 | 0 |
| `test_session_end_fatal.py` | 1 | 0 | 0 |
| `test_session_freed_emu.py` | 3 | 0 | 0 |
| `test_session_ready.py` | 8 | 0 | 0 |
| `test_session_rec.py` | 19 | 0 | 0 |
| `test_session_snapshot.py` | 5 | 0 | 0 |
| `test_session_stub_ratchet.py` | 3 | 0 | 0 |
| `test_shadow_engine.py` | 11 | 0 | 0 |
| `test_shadow_events.py` | 3 | 0 | 0 |
| `test_shadow_replay.py` | 9 | 0 | 0 |
| `test_silence_hold_watchdog.py` | 6 | 0 | 0 |
| `test_sim_enable_gate_emu.py` | 4 | 0 | 0 |
| `test_sim_help.py` | 11 | 0 | 0 |
| `test_sim_restart_enable_emu.py` | 4 | 0 | 0 |
| `test_sim_stack_parity.py` | 3 | 0 | 0 |
| `test_single_source.py` | 4 | 0 | 0 |
| `test_slipguard.py` | 19 | 0 | 0 |
| `test_space_box.py` | 7 | 0 | 0 |
| `test_space_box_pivot.py` | 3 | 0 | 0 |
| `test_space_key.py` | 3 | 0 | 0 |
| `test_space_search.py` | 3 | 0 | 0 |
| `test_stickerfit.py` | 11 | 0 | 0 |
| `test_stop_admission_commit.py` | 8 | 0 | 0 |
| `test_stop_admission_latency.py` | 3 | 0 | 0 |
| `test_stop_gaps_round7.py` | 2 | 0 | 0 |
| `test_stop_install_window.py` | 1 | 0 | 0 |
| `test_stop_lock_order.py` | 1 | 0 | 0 |
| `test_stop_never_lost.py` | 8 | 0 | 0 |
| `test_stop_scenarios.py` | 4 | 0 | 0 |
| `test_stop_sends_trim_freeze.py` | 9 | 0 | 0 |
| `test_stop_trim_freeze.py` | 8 | 0 | 0 |
| `test_stop_trim_freeze_writes.py` | 9 | 0 | 0 |
| `test_stop_zero_consistency.py` | 6 | 0 | 0 |
| `test_stopnote.py` | 15 | 0 | 0 |
| `test_stopnote_busy.py` | 3 | 0 | 0 |
| `test_storage.py` | 4 | 0 | 0 |
| `test_stream_omega.py` | 18 | 0 | 0 |
| `test_stream_verb.py` | 1 | 0 | 0 |
| `test_streamana.py` | 9 | 0 | 0 |
| `test_strict_cache.py` | 21 | 0 | 0 |
| `test_stub_conformance.py` | 10 | 0 | 0 |
| `test_supply_restore_dark_emu.py` | 3 | 0 | 0 |
| `test_supplywant.py` | 9 | 0 | 0 |
| `test_tape_export.py` | 28 | 0 | 0 |
| `test_tape_export_imu.py` | 3 | 0 | 0 |
| `test_tape_route.py` | 1 | 0 | 0 |
| `test_tickwarm.py` | 1 | 0 | 0 |
| `test_tiltwatch.py` | 19 | 0 | 0 |
| `test_trial_finish.py` | 4 | 0 | 0 |
| `test_trialmeter.py` | 15 | 0 | 0 |
| `test_trim_freeze_owners.py` | 1 | 0 | 0 |
| `test_trip_doubt_daemon_emu.py` | 2 | 0 | 0 |
| `test_turn_apply.py` | 13 | 0 | 0 |
| `test_turn_recovery_emu.py` | 1 | 0 | 0 |
| `test_turn_under_drive.py` | 2 | 0 | 0 |
| `test_turnres.py` | 16 | 0 | 0 |
| `test_turns_away_from_home_emu.py` | 1 | 0 | 0 |
| `test_turns_proven_gate.py` | 28 | 0 | 0 |
| `test_units.py` | 734 | 0 | 0 |
| `test_unknown_ball_emu.py` | 3 | 0 | 0 |
| `test_unsafe_sweep.py` | 7 | 0 | 0 |
| `test_usb.py` | 3 | 0 | 0 |
| `test_verbs.py` | 23 | 0 | 0 |
| `test_verbs_parity.py` | 6 | 0 | 0 |
| `test_vision_board.py` | 4 | 0 | 0 |
| `test_vision_latency.py` | 14 | 0 | 0 |
| `test_vision_stream_guard.py` | 4 | 0 | 0 |
| `test_visioncal.py` | 32 | 0 | 0 |
| `test_visioncal_proof.py` | 1 | 0 | 0 |
| `test_visiontrim.py` | 4 | 0 | 0 |
| `test_visiontrim_session_probe.py` | 4 | 0 | 0 |
| `test_visionzero.py` | 19 | 0 | 0 |
| `test_visual.py` | 4 | 0 | 0 |
| `test_waiting_report.py` | 9 | 0 | 0 |
| `test_walkbatch.py` (wall-time: 1 passed, 0 failed) | 38 | 0 | 0 |
| `test_wallclock_rules.py` | 2 | 0 | 0 |
| `test_watch_session_swap.py` | 2 | 0 | 0 |
| `test_wire.py` | 12 | 0 | 0 |
| `test_wire_golden_frames.py` | 53 | 0 | 0 |
| `test_wiring.py` | 16 | 0 | 0 |
| `test_wiring_emu.py` | 6 | 0 | 0 |
| `test_wiring_motion.py` | 33 | 0 | 0 |
| `test_wiring_motion_emu.py` | 1 | 0 | 0 |
| `test_write_path_guard.py` | 4 | 0 | 0 |
| `test_write_path_guard_synthetic.py` | 16 | 0 | 0 |
| `test_write_path_primitive_names.py` | 3 | 0 | 0 |
| `test_zero_admission_writers.py` | 3 | 0 | 0 |
| `test_zero_commit_guard.py` | 3 | 0 | 0 |
| `test_zero_fault_recovery.py` | 10 | 0 | 0 |
| `test_zero_lock_hold.py` | 11 | 0 | 0 |
| `test_zero_writes_end_the_state.py` | 11 | 0 | 0 |
| `test_zerocheck.py` | 27 | 0 | 0 |
| `test_zerocheck_write.py` | 12 | 0 | 0 |
| `test_zerogate.py` | 6 | 0 | 0 |
| `test_zeros_frame_log.py` | 2 | 0 | 0 |
| `test_zone_budget.py` | 9 | 0 | 0 |
