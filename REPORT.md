DONE

# Shard 6/6 of `train-1224`: green, nothing to fix

Tested commit: `1ef8e74932ea5283dd452844077e9facc2dfb796`, 97 commits on top of `origin/main` at `f5337802e`.
Verdict: `cloud/green-train-1224-6of6` (`56f74e2f6`), exit code 0.
Machine: Linux x86_64, 4 CPUs, 15 GiB, root, after `npm run bootstrap` (exit code 0). The shard took about 11 min, 4 files at a time.

## Counts

| | |
|---|---|
| files the train reaches (files that are all timing tests left out by the tool) | 765 |
| files in this shard | 127 |
| green | 127 |
| red twice | 0 |
| red once, green on the rerun | 0 |
| tests that ran and passed | 1149 |
| tests skipped | 3, in 2 files |

## Red files

None, so no file was run on `origin/main` for comparison.

## Fix commits

None. `cloud/train-fix-6` was not pushed.

## Left for the Macs from this shard

`uv run python -m source.cloudgreen left train-1224 <the 127 files>` prints 2 files. Everything in them that can run on Linux passed; each has tests that need macOS:

- `tests/test_fw_flash_cut.py` (25 passed, 1 skipped): `test_the_pin_takes_the_state_dir_from_the_hub_plist_when_the_caller_exports_none` needs `plutil`.
- `tests/test_rtcore_contract.py` (43 passed, 2 skipped): `test_ship_stamps_the_binary_it_sends_so_felix_s_env_source_judges_it_current` and `test_ship_sends_a_binary_whose_cache_stamp_was_wrong_only_after_writing_it_again`; `--ship` refuses anything but Darwin/arm64.

## Not in the verdict

Two tests in green files are marked `timing` one by one. The tool deselects them and does not count them as skipped, and `cloudgreen left` does not list their files:

- `tests/test_camd_lazy.py::test_a_snap_while_idle_gets_a_frame_decoded_for_it`
- `tests/test_readhist_clock.py::test_link_time_at_a_monotonic_instant_is_link_time_then`

Run here by hand, alone on the idle machine: both passed, 3 runs of 3. The train changes neither file.
