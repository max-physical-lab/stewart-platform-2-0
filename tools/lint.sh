#!/bin/sh
# npm run lint [-- --all]: the push gate (CLAUDE.md rule 8). Static checks, and the repo-rule tests (source scans; their conftest and
# a few imports load numba/space, ~0.5 GB each, which the memory gate sees): they run outside the lane (basedpyright peaks ~1.6 GB; the
# memory gate stops it if the machine is short).
#
#   ruff check .            zero hits, whole repo, 0.1 s (pyproject.toml [tool.ruff]: E9, F, B, BLE, C901 at the ratchet max-complexity)
#   ruff format --check .   zero files to reformat, whole repo, ~0.2 s (line-length: pyproject.toml; swept once 2026-12-07, #158)
#   tsc -p tsconfig.json    zero errors, all of web/ (and the hwc modules it imports), 2–4 s (checkJs, @types/three 0.160 for the CDN's three)
#   lint-imports            the package layers kept (pyproject.toml [tool.importlinter]: a lower package never imports a higher one), ~2 s
#   basedpyright            (tools/strict_gate.py, one run with the strict ratchet below) no error beyond .basedpyright/baseline.json. A whole-repo run is 20 s idle and
#                           36 s at load 7 (413 files, 1.6 GB), so the default checks the .py files changed
#                           since BASE (committed, staged, unstaged, untracked); --all
#                           (npm run lint:all) checks everything: before a sweep, or after changing a
#                           signature other files call. A fixed hit leaves the baseline when
#                           `uv run basedpyright --writebaseline` rewrites it.
#   knip                    no unused export under web/, tests/, tools/ (knip.json; #139): an export nothing imports is dead code
#   strict typing           tools/strict_gate.py: every path listed in pyproject [tool.basedpyright] strict stays strict-clean on every run,
#                           and a changed module that passes strict must be listed (--all: every tracked module). #160
#   strict JS               tools/strict_gate_js.py: the same ratchet for web/*.js over tsconfig.strict.json's "files" (strict: true). #160
#   complexity              tools/complexity_gate.py: no new or grown function over CC 16 or 50 statements (baseline shrinks only; #162); host/ and
#                           tests/ may not grow faster than a daily line budget (net-line budget, #1028)
#   rules, ratchets, guards, hub-imports, real-imports
#                           the source-scanning repo-rule tests (main went red on them when a push skipped them: private_reach, handler_registry,
#                           import cycles, the 500-line cap). rules: test_repo_rules (27 s, as long as basedpyright); ratchets: getattr,
#                           handler_registry, private_reach, session_stub, import_cycles, entrypoints; guards: cli_machine_reads, lazy_imports, skip_rules,
#                           wallclock_rules, one_implementation, legs_retired, jitcache_guard, plan_ids, vendor_three, emu_child_imports;
#                           hub-imports and real-imports: a fresh process imports the hub / the real modules and names what got loaded
#                           (17 s each, so one stage each). They see no built products (SP2_ASSETS_DIR). Left out: test_write_path_guard (85 s), the tests that need built web/assets
#                           (test_imports, test_calib, test_geometry_docs, test_assets_fresh) and every other file, which takes the sim stack.
#   regen                   tools/regen.py --check: the files the repo derives from its own code (the page's verb rows, the power fixtures, the refusals, the
#                           firmware test vectors) are what their generators make now; the fix is `sh tools/regen.sh` (one table, #1017)
#   allowances              tools/allowance_gate.py: the "may only shrink" files (complexity baseline, eslint suppressions, lizard
#                           whitelist, the ratchets' ALLOWED) against BASE: no new key, no raised count (audit-5)
#
# Every step runs (in parallel, see `step` below; the type check after the others, alone: all together they peaked at 2.0–2.7 GB,
# in turn at 1.6–2.0 GB, ~25 s longer, and a Mac with the apps open could not take 2.7 GB), each is timed, the exit status is
# 1 if any failed. A new Python hit is fixed, not baselined: only a hit the checker gets wrong goes in as `# pyright: ignore[rule]` / `# noqa: Bxxx`, with why.
set -u
cd "$(dirname "$0")/.." || exit 2

# BASE: the commit every changed-file scope diffs from (the Python gates, the strict gates, the ratchets). Unset: the merge-base with
# origin/main. CI sets it to the pushed range's start (github.event.before, or the PR's base): on a push to main, origin/main is the
# pushed commit itself, so the merge-base is HEAD and the scope would be empty.
base=${BASE:-}
case $base in ''|0000000000000000000000000000000000000000)
  base=$(git merge-base HEAD origin/main) || {  # no fallback: a BASE of HEAD empties every changed-file scope and each gate says ok (#700)
    echo "lint: no BASE: origin/main is absent or shares no history with HEAD, so the changed-file checks would judge nothing. git fetch origin, or set BASE=<commit>." >&2
    exit 2
  } ;;
esac
git cat-file -e "$base^{commit}" 2>/dev/null || { echo "lint: BASE '$base' is not a commit in this checkout" >&2; exit 2; }

all=
for a in "$@"; do
  case $a in --all) all=1 ;; *) echo "usage: sh tools/lint.sh [--all]" >&2; exit 2 ;; esac
done
# nothing differs from BASE (HEAD already in origin/main, a clean tree): every changed-file gate would judge an empty list and say ok (#722)
[ -n "$all" ] || ! git diff --quiet "$base" || [ -n "$(git ls-files --others --exclude-standard)" ] || {
  echo "lint: nothing differs from BASE $(echo "$base" | cut -c1-8), so the changed-file checks would judge nothing. Set BASE=<commit>, or --all." >&2
  exit 2
}

# The stages are independent, so each runs as a background job (the lint takes the longest stage, not the sum). A stage's output and
# its status line are printed in the order the stages were named, after all of them finished.
res=$(mktemp -d) || { echo "lint: no temp dir" >&2; exit 2; }
trap 'rm -rf "$res"' EXIT
# The verdict is the commit's: built products (web/assets, gitignored) are not in it, so the tests here see none, as a fresh clone
# does (a stale set in this checkout failed them until it was rebuilt: stewart #797).
export SP2_ASSETS_DIR="$res/no-assets"
names=
step() { # step <name> <command …>
  name=$1; shift
  names="$names $name"
  ( t0=$(date +%s)
    if "$@" >"$res/$name.out" 2>&1; then r=ok; else r=FAILED; fi
    echo "lint: $name $r ($(($(date +%s) - t0)) s)" >"$res/$name.status" ) &
}

step ruff uv run ruff check . --output-format concise
# tsc resolves the pages' "hwc/…" imports through .hwc-web (gitignored), a link to hwc's browser modules (`uv run hwc path web`)
ln -sfn "$(uv run hwc path web)" .hwc-web
step tsc npx --no-install tsc -p tsconfig.json
step baseline uv run python tools/baseline_guard.py  # empty by rule (tools/baseline_guard.py)
step imports uv run lint-imports --no-cache  # the package layers (pyproject.toml [tool.importlinter])
step depcruise npx --no-install depcruise --config .dependency-cruiser.control.cjs --output-type err web/control  # no import cycle under web/control (.dependency-cruiser.control.cjs)
step knip npx --no-install knip --include exports,types,nsExports --no-progress  # no unused export under web/, tests/, tools/ (knip.json entries; knip 6.45.1, pinned in package.json)
# web/ function-size gate (#163, ADR-0017, a ratchet: complexity 15 and 80 lines; eslint.config.mjs, eslint-suppressions.json, whose offender list may only shrink)
step eslint npx --no-install eslint web
# firmware/g474 core and src function-size gate (#164, a ratchet: CCN 15 and 50 lines; firmware/g474/whitelizard.txt, whose list may only shrink)
step lizard uvx lizard==1.26.1 -W firmware/g474/whitelizard.txt firmware/g474/core firmware/g474/src -C 15 -L 50 -w

# Python gates on the .py files changed since BASE (committed, staged, unstaged, untracked); never the whole repo.
pyfiles=$( { git diff --name-only --no-renames --diff-filter=ACMR "$base" -- '*.py'; git ls-files --others --exclude-standard -- '*.py'; } | sort -u | while read -r f; do [ -f "$f" ] && echo "$f"; done)
# ruff format: the whole repo is formatted (pyproject.toml [tool.ruff] line-length; swept once 2026-12-07, so a one-line edit never
# reformats its whole file: #158)
step ruff-format uv run ruff format --check .
# vulture: dead code at >= 80 % (pyproject [tool.vulture]; the whitelist is tools/vulture_whitelist.py, scanned as code)
step vulture uv run vulture
# the JS half (tools/strict_gate_js.py, #160): tsconfig.strict.json's listed web/ modules stay strict-clean and a changed web/ module
# that passes strict is listed there. The changed web/*.js, as above.
if [ -n "$all" ]; then
  step strict-js uv run python -I tools/strict_gate_js.py --all
else
  jsfiles=$( { git diff --name-only --no-renames --diff-filter=ACMR "$base" -- 'web/*.js'; git ls-files --others --exclude-standard -- 'web/*.js'; } | sort -u | while read -r f; do [ -f "$f" ] && echo "$f"; done)
  # shellcheck disable=SC2086 — paths in this repo have no spaces
  step strict-js uv run python -I tools/strict_gate_js.py $jsfiles
fi
# function size and complexity: no new or grown function over CC 16 or 50 statements (format-invariant) (tools/complexity_gate.py, #162; tools/complexity_baseline.json only shrinks)
step complexity uv run python -I tools/complexity_gate.py
# every "only shrinks" allowance file, judged against BASE (not the tree that raised it): no new key, no raised count (tools/allowance_gate.py, audit-5)
step allowances uv run python -I tools/allowance_gate.py "$base"
# every type suppression names its rule and states its reason on the same line (tools/suppression_gate.py, #160; PGH003 covers the blanket form)
step suppression uv run python -I tools/suppression_gate.py
# every derived fixture is what its generator makes now (tools/regen.py): one line says to run `sh tools/regen.sh`
step regen uv run python -I tools/regen.py --check
# the repo-rule tests (see the header): source scans, run here so a push cannot skip them. One stage per slow file, so the lint takes the longest one.
pt='env SP2_STAGED=1 uv run pytest -q -p no:cacheprovider'  # (SP2_STAGED: a gate's run is not an estimate sample, tests/conftest.py)
step rules $pt tests/test_repo_rules.py
step ratchets $pt tests/test_getattr_ratchet.py tests/test_handler_registry.py tests/test_private_reach_ratchet.py tests/test_session_stub_ratchet.py tests/test_stub_conformance.py tests/test_fake_names.py tests/test_import_cycles.py tests/test_entrypoints.py
step guards $pt tests/test_lazy_imports.py tests/test_skip_rules.py tests/test_wallclock_rules.py tests/test_one_implementation.py tests/test_legs_retired.py tests/test_jitcache_guard.py tests/test_plan_ids.py tests/test_vendor_three.py tests/test_emu_child_imports.py tests/test_cli_machine_reads.py
step hub-imports $pt tests/test_hub_startup_heavy_imports.py
step real-imports $pt tests/test_real_no_sim_imports.py

# The Python types (one stage, tools/strict_gate.py: basedpyright's own check and the strict-typing ratchet in one run, #160 #920; the
# scope is computed in it). The check's scope: the changed files and their
# importers (tools/pyright_scope.py): a name removed from a module is an error in the files that import it (--no-renames: a moved
# module's old path comes as deleted, so the files still importing it are checked). --all: the whole repo.
# basedpyright's environment is the interpreter `uv run` uses: pyproject [tool.basedpyright] venvPath/venv name `.venv` beside it, and a lane copy of
# the tree (felix: /tmp/sp2-run-*) has none, which pyright reports as an error (#574). `.venv` there is a link to the interpreter's own prefix
# (gitignored; the lane copy is removed after the job).
[ -e .venv ] || ln -s "$(uv run python -I -c 'import sys; print(sys.prefix)')" .venv
types() { uv run python -I tools/strict_gate.py "$@"; }
stage_basedpyright() {
  if [ -n "$all" ]; then types --all; return; fi
  changed=$( { git diff --name-only --no-renames --diff-filter=ACMRD "$base" -- '*.py'; git ls-files --others --exclude-standard -- '*.py'; } | sort -u)
  rc=0 scoped=
  if [ -n "$changed" ]; then
    # shellcheck disable=SC2086 — paths in this repo have no spaces
    if ! scoped=$(uv run python -I tools/pyright_scope.py $changed); then  # (empty: only deleted files, imported by nothing)
      echo "lint: tools/pyright_scope.py failed: the type check's scope is unknown" >&2; rc=1
      scoped=$(for f in $changed; do [ -f "$f" ] && echo "$f"; done)  # the changed files that still exist, at least
    fi
  fi
  # shellcheck disable=SC2086 — paths in this repo have no spaces
  types $pyfiles --scope $scoped || rc=1  # (it runs with nothing changed too: a listed path's closure may have changed under it)
  return $rc
}
wait  # basedpyright alone: the biggest step, ~1.4 GB warm and 2.2 cold (the header)
step basedpyright stage_basedpyright

wait
failed=
for name in $names; do
  cat "$res/$name.out"
  cat "$res/$name.status" >&2
  case $(cat "$res/$name.status") in *" $name ok "*) ;; *) failed="$failed $name" ;; esac  # (a stage that died before its status has not passed: #722)
done
[ -z "$failed" ] || { echo "lint: failed:$failed" >&2; exit 1; }
