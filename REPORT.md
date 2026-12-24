# cloud/env: a cold cloud machine is bootstrapped in 34-38 s once the tables are shared (285 s before); the first test still compiles kernels for 2-2.5 min, which only a setup script removes

Branch `cloud/env`, commit `238b20db7`. Lint green. Machine: 4 CPUs, x86_64.

## Numbers

`npm run bootstrap`, each run in a new `--depth 50` clone with no `.venv`, `node_modules`, products, daemon, Rust toolchain, uv/npm/cargo/numba caches or apt programs:

| Commit under test (rebased onto `cloud/env`'s work) | Tables not shared yet | Tables shared |
|---|---|---|
| `origin/main` | 196 s (1) | 38 s, 37 s |
| `origin/train-1224` | 237 s, measured and published both tables | 34 s |
| `origin/train-1225` | not needed: took train-1224's, 36 s | 35 s |
| `origin/gatecost` | not needed: took main's, 39 s | 35 s |
| `origin/train-1225` with its own bootstrap (before) | 285 s on every machine | - |
| Same checkout, run again | - | 6 s |

(1) Measured with an earlier version of the branch, without `--unshallow` and apt. `origin/main`'s own bootstrap was not timed whole: it ends with rc 1 and no products, after about 30 s of steps.

Steps on a cold machine, before any change (one after another): `uv sync` 9.4 s, `npm ci` 4.4 s, archive download 4 s + sha256 and unpack 2 s, judge 8.9 s cold and 1.5 s warm, felix absent 1.5 s, Rust toolchain 11.2 s, `sp2-daemon` 10.6 s, firmware library 3.4 s, delivery table 152 s, ball lag 33 s.
Steps after: installs, git history, daemon and apt side by side 13 s; download, judge, tables, judge about 23 s; last judge 1.5 s.

`tests/test_motor_supply_emu.py` on a bootstrapped train-1225: 15 passed, 163 s of tests, 320 s of wall time. The difference is the kernel compile below.
Of the 37 test files at import distance 1, 36 are green. `test_delivery_version.py` is red on x86_64 because its bound is 1e-9 and this CPU reads 2.7e-9 away; train-1225 already has the fix (`1a44834d3`). It also shows that a table measured on Linux equals the Mac's to about 3e-9 (one seed and phase).

## How it works

- All four branches lack only `delivery.json` and/or `ball_lag.json` against main's published archive. So the shared unit is the table, about 17 KB raw, not the 60 MB set.
- `tools/products_made.py` (new) keeps them on one branch, `cloud/made`. Key: a digest of the terms and inputs the judge compares. `products-fetch.sh` downloads main's archive, adds the tables that fit, and the judge decides before anything is placed.
- With no table for the key, `products-fetch.sh --repair` measures here (the judge's existing remedy) and publishes. If the judge still refuses, what was there comes back.
- A copy that needs a real build stops after 28 s with rc 1 and names `jobdesk deploy-build <sha>`, as before (tried with a changed `twin/materials.json`).
- Old tables: the 20 newest of each kind stay in the branch's tree.
- `cloud/made` is never read by `products.yml`, and the new code never writes to the release: main's published set cannot change through it.
- `tools/ci_products.py` now also rebuilds a stale ball lag. Without this, main's publisher stops publishing when the trains' ball-set change lands.

## Decisions

- **Where**: this session cannot upload a release asset (415: only JSON bodies pass), push a ref outside `refs/heads` (403) or delete a branch (403). I did not look for a way round. That leaves a branch; it must be small and must never need deleting, hence one append-only branch, never forced. A normal clone does download it: a few KB per table.
- **Daemon and firmware**: not shared. The daemon (22 s with its toolchain) builds while `uv sync` runs, so it adds nothing. The firmware library is 3.4 s.
- **Two commits from the train are in `cloud/env`** (`0f28be3` without its docs line, `7762e6a`): the train rewrites the same scripts. A rebase onto train-1224, train-1225 or gatecost is clean and drops the copies. A merge conflicts, so rebase.
- **No waiting between machines**: machines started together on a new key each measure. Let one finish bootstrap (about 4 min) before starting the other 11.

## Different from the brief

- Only the two measured tables are shared. A full set after a mesh change still comes from a Mac, because 60 MB has no place a cloud session may write.
- During a repair `web/assets` holds a copy the judge calls repairable, not fresh; it stays only if the judge then accepts it.
- The sha256 of a table sits in the same file as the table: it catches damage, not a hostile writer. Whoever can push to the repository can publish a table.
- A branch gets all this only once it contains `cloud/env`.

## Proposal: setup script (the user's setting, not changed)

On a cold machine the first test that opens a hub waits 145 s for numba to compile (4 s warm). The tests' own warm-up does it (`tests/kernwarm.py`); it is 8 MB packed per source state, too big for the branch. A snapshot can carry it. Use an environment for this repository, not the Default one, which all repositories share. Paste **after the train has landed** (`ensure_hub` is not on main yet):

```bash
#!/bin/bash
if [ -d stewart-platform-2-0 ]; then
  cd stewart-platform-2-0
  timeout 270 bash -c 'npm run bootstrap && uv run python -c "from tests import kernwarm as k; k.ensure(); k.ensure_hub()"' || true
fi
```

| train-1225 | Without | With |
|---|---|---|
| The script itself (once per snapshot, about every two days) | - | 190 s |
| Bootstrap in a new checkout | 35 s | 27 s |
| First hub test | 145 s | 8 s |

I ran that text here, then replaced the checkout with a new clone. The `timeout` keeps it under the five minutes above which nothing is cached.

## Not verified

- A real snapshot: whether it restores these caches, and whether later machines have the same CPU type (numba compiles again if not).
- The Mac paths: `bootstrap.sh` with jobdesk was only tested with stand-ins, and `products.yml` was not run.
- Two real machines publishing at the same moment (tested with two clones of a local repository).

## Left behind

`cloud/made-probe-env` (an empty commit, my test of branch deletion) and `cloud/claim-env`: I may not delete them. Please delete the first; keep `cloud/made`.
