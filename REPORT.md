DONE

Shard 5/6 of `train-1224`, tested at `1ef8e74932ea5283dd452844077e9facc2dfb796` (base `origin/main` `f5337802e`): **no red file, no fix needed.**

## Counts

| | |
|---|---|
| Files the train reaches (timing file left out) | 765 |
| Files in this shard | 127 |
| Red | 0 |
| Red once, green on the rerun | 0 |
| Tests that ran, all passed | 1830 |
| Tests skipped | 8, in 3 files |
| Wall time, 4 files at a time | 10 min |

The verdict is on `cloud/green-train-1224-5of6` (`a40cae3c3`), one commit on top of the tested one.
Machine: a cloud container, linux x86_64, 4 CPUs, 15 GiB, root. `npm run bootstrap` ended with 0.

## Red files

None. There is no `cloud/train-fix-5`: there was nothing to fix. No file was run on `origin/main`, since none was red.

## Left for the Mac from this shard

`source.cloudgreen` does not count a file with a skipped test as green, so `tools/ship.sh` runs these three again.
The train changes none of the three files: the same skips are on `origin/main`.

| File | Passed | Skipped | Why it skips here |
|---|---|---|---|
| `tests/test_assets_pull.py` | 27 | 5 | the container is root: root moves through a read-only directory (4), mode bits do not refuse root (1) |
| `tests/test_deploy_scripts.py` | 21 | 1 | `plutil -lint` exists only on macOS |
| `tests/test_vision_detect.py` | 23 | 2 | no saved REAL frames and no board-still clips on this machine |

## Not covered here

- `tests/test_realpowerup_emu.py`: the one reached file that holds timing tests. `cloudgreen` leaves it out of every shard; it runs with `jobdesk timing`.
- The node tests and the lint gate: not part of a shard.
- Each file ran once. A test that fails only now and then can still be in this shard.
