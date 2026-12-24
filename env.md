# A cloud machine ready to test in under a minute, for any pushed commit

Branch: `cloud/env`, cut from `origin/main`. Report: `review/env`. Rules: `common.md`.

## Goal
Every cloud machine that tests a branch first runs `npm run bootstrap`. With 8 to 12 machines per push (about 20 may work at once for the whole account), whatever it does is paid that many times, and when it fails nothing is tested. Today it can fail: for the branch `gatecost` it ended with "delivery.json is stale: the timing model changed" and no remedy, because the published products (`web/assets`, `cad/out`, a 60 MB archive on the public GitHub release `products`) are only ever main's, published every six hours by `.github/workflows/products.yml` from one Mac. For branches where only the delivery table or the like is stale, each machine repairs it itself, about 3 minutes.

## Wanted
- **Products per version, made once, shared by all.** The set of built products is found by what it was built from (a digest of the inputs the judge `source/assetsfresh.py` already looks at), not by "the newest". `tools/products-fetch.sh` takes the set that fits this checkout. The first machine that has to repair or build one publishes it, so the others only download. Work out where: the GitHub release `products` (public read over HTTPS; can a cloud session upload an asset there with the credentials it has? try with a small file and remove it), or a git ref outside `refs/heads` (so that a normal clone never downloads it), or something better you find. Nothing may need a new account, a key or a paid service. Old sets are removed by a rule you state.
- **The stale delivery case has a remedy on Linux**: find what `npm run delivery` and the other repairs need, and make bootstrap (or the publisher) do it when the judge says that is all that is stale. If a kind of staleness truly needs a long build, bootstrap says so at once and names the command, as now.
- **`sp2-daemon` for Linux** (Rust, `rtcore/`) and the firmware's test build: find out how long a cold machine spends building them and in which test they are first built. If it is more than some seconds, share them the same way (by the digest of their inputs), with the build as the fallback.
- **Measure every step of bootstrap on a cold machine** (`uv sync`, `npm ci`, fetch, unpack, judge, build) before you change anything, and again after. Goal: ready in under 60 s when the set exists. Run independent steps side by side if that wins time.
- State in the report what a setup script of the cloud environment would save on top (the documentation: https://code.claude.com/docs/en/cloud-environments.md, "Environment caching"), with the exact text to paste, measured by running that text in your machine. It is the user's setting: only propose it.

## Limits
- Files that are yours: `tools/bootstrap.sh`, `tools/products-fetch.sh`, a publisher beside it, `tools/assets-pull.sh` (only if needed), `tools/ci_products.py`, `source/assetsfresh.py`, `.github/workflows/products.yml` (it may only get simpler), their tests and docs. Another session owns `source/cloudgreen.py`, `tools/ship.sh`, `tools/lint.sh`; a third one the slowest test files. Do not touch those.
- The judge decides what is fresh, before and after: no copy is placed that it refuses, a download is checked against its sha256, an archive holds only the paths it may hold.
- A published set must never be able to change what main's own published set is.
- Commit in steps that each stand alone; push `cloud/env` after each finished step, lint green.

## Proof
In your machine: remove `web/assets`, `cad/out`, the daemon and the caches; time `npm run bootstrap` for `origin/main`, `origin/train-1224`, `origin/train-1225` and `origin/gatecost`, the second time with the set published. Then run `sh tools/test-one.sh tests/test_motor_supply_emu.py` on it.
