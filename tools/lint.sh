#!/bin/sh
# npm run lint [-- --all]: the push gate (CLAUDE.md rule 8). Static checks, and the repo-rule tests (source scans; their conftest and
# a few imports load numba/space, ~0.4 GB each, which the memory gate sees): they run outside the lane.
#
#   ruff check .            zero hits, whole repo, 0.1 s (rule set and max-complexity: pyproject.toml [tool.ruff.lint])
#   ruff format --check .   zero files to reformat, whole repo, ~0.2 s (line-length: pyproject.toml; swept once 2026-12-07, #158)
#   tsc -p tsconfig.json    zero errors, all of web/ (and the hwc modules it imports), 2–4 s (checkJs; three version: package.json)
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
#   complexity              tools/complexity_gate.py: no new or grown function over CC 16 or 50 statements (baseline shrinks only; #162)
#   rules, hub-imports, real-imports
#                           the source-scanning repo-rule tests (main went red on them when a push skipped them: private_reach, handler_registry,
#                           import cycles, AST module-size warning), ONE pytest process: test_repo_rules, the ratchets (getattr, handler_registry,
#                           private_reach, session_stub, stub_conformance, import_cycles, entrypoints) and the guards (cli_machine_reads,
#                           lazy_imports, skip_rules, wallclock_rules, declared_scans, one_implementation, legs_retired, jitcache_guard, plan_ids, vendor_three,
#                           emu_child_imports). Each scan reads its per-file facts from tests/scanfacts.py (cached by the file's content, on this
#                           machine): a run parses the files that changed, and its verdict is the cold run's. hub-imports and real-imports: a
#                           fresh process imports the hub / the real modules and names what got loaded (10 s each, so one stage each). They see no
#                           built products (SP2_ASSETS_DIR). The rules stage also holds test_python_runner_retired (the #1303 tombstone),
#                           test_agentbench_coverage (every agent verb has its place in the benchmark's tables), test_regen (the
#                           .gitattributes driver list is regen.py's table) and test_jobdesk_rules (.jobdesk.toml's own regexes).
#                           test_write_path_guard rescans host/** (66 s measured): its own stage, only when the diff touches
#                           host/ (or --all). Left out: the tests that need built web/assets (test_imports, test_calib,
#                           test_geometry_docs, test_assets_fresh) and every other file, which takes the sim stack.
#   regression, step-trailer
#                           the two range checks over $base..HEAD, so the gate that admits work to main judges the same commits CI does:
#                           a Fixes commit that changes production code carries a test or a No-test trailer
#                           (tools/regression_test_check.py, #156); a cad/*.step change carries Shapr3D-export:/Vendor-model:
#                           (tools/step_trailer_check.py, rule 7). Both judge $base..HEAD here, as they judged the pushed range there.
#   regen                   tools/regen.py --check: the files the repo derives from its own code (the page's verb rows, the power fixtures, the refusals, the
#                           firmware test vectors) are what their generators make now; the fix is `sh tools/regen.sh` (one table, #1017)
#   allowances              tools/allowance_gate.py: the "may only shrink" files (complexity baseline, lizard
#                           whitelist, the ratchets' ALLOWED) against BASE: no new key, no raised count (audit-5)
#
# The steps run in TIERS (see `step`/`apart`/`settle` below): 0 the environment (1 s); 1 the cheap static checks, the formatters
# and the gates (the six JS checks — tsc, strict-js, eslint, knip, depcruise, depcruise-agent — only when the diff touches a JS-relevant file, see
# js_changed below); 2 the repo-rule tests, the type check and the two import-isolation tests, the likeliest failures and the longest
# steps, with vulture. Within a tier the steps run at once, but for its memory-heavy groups, which take turns (`apart`): the peak is one
# group's, under 1.5 GB, not their sum. A tier with a failure ends the run (exit 1, that tier's failures printed): the 25 failed runs of 12-14 lost 40-120 s
# each to stages that could not change the verdict (#1022). SP2_LINT_KEEP_GOING=1 runs every tier (CI), and with SP2_LINT_AT_ONCE=1, on a machine
# that has nothing else to do, all of them are one: no step waits for another. Each is timed. A new Python hit is fixed, not
# baselined: only a hit the checker gets wrong goes in as `# pyright: ignore[rule]` / `# noqa: Bxxx`, with why.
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

# The stages run as background jobs in TIERS, cheapest first: every stage of a tier runs at once, the tier's outputs print together, and a tier
# with a failure ends the run there (the later tiers' CPU is not spent on a tree that already fails; the author fixes and runs again, the
# first tiers cost seconds). SP2_LINT_KEEP_GOING=1 runs every tier anyway (CI: it has no queue to wait in, and wants the full list).
res=$(mktemp -d) || { echo "lint: no temp dir" >&2; exit 2; }
trap 'rm -rf "$res"' EXIT
# The verdict is the commit's: built products (web/assets, gitignored) are not in it, so the tests here see none, as a fresh clone
# does (a stale set in this checkout failed them until it was rebuilt: stewart #797).
export SP2_ASSETS_DIR="$res/no-assets"
tier= failed=
step() { # step <name> <command …>
  name=$1; shift
  tier="$tier $name"
  ( t0=$(date +%s)
    if "$@" >"$res/$name.out" 2>&1; then r=ok; else r=FAILED; fi
    echo "lint: $name $r ($(($(date +%s) - t0)) s)" >"$res/$name.status" ) &
}
apart() { [ -n "${SP2_LINT_AT_ONCE:-}" ] || wait; } # apart: the steps started so far end before the next ones start (no verdict yet: settle still
# prints every failure of the tier). SP2_LINT_AT_ONCE=1: they do not wait, for a machine whose memory is its own (source/cloudwork.py, the merge
# queue's runner)
settle() { # settle: wait for the stages of this tier, print the failures' output and every stage's status line in the order named;
  # exit 1 after a tier with a failure (unless KEEP_GOING). A passing stage's output stays in its file: ~40 success lines buried the
  # Tier-2 statuses at the end of a jobdesk wait's tail.
  wait
  bad=
  for name in $tier; do
    case $(cat "$res/$name.status" 2>/dev/null) in *" $name ok "*) ;; *) bad="$bad $name"; cat "$res/$name.out" ;; esac  # (a stage that died before its status has not passed: #722)
    cat "$res/$name.status" >&2
  done
  tier=
  failed="$failed$bad"
  [ -z "$bad" ] || [ -n "${SP2_LINT_KEEP_GOING:-}" ] || { echo "lint: failed:$failed (the later tiers did not run: fix these, run again)" >&2; exit 1; }
}

# Whether the six JS checks will run, settled before Tier 0 (which exists for them): the diff vs $base — the same base the rust gate
# below diffs, so CI's merge_group range (BASE from the workflow) scopes this exactly as it scopes rust — touches a JS subject (web/
# JS/TS/HTML, the JS tests and tools knip scans), a manifest or config those checks resolve through (package.json/lock, tsconfig*,
# eslint/knip/depcruise configs, pyproject.toml/uv.lock for the hwc pin tsc resolves), or a checker script itself. Any untracked file
# also runs them: its path is not yet known to be outside that set, and guessing would skip a check silently (CLAUDE.md rule 13).
js_changed=$( { git diff --name-only --no-renames "$base" -- \
  'web/*.js' 'web/*.mjs' 'web/*.ts' 'web/*.html' 'tests/*.mjs' 'tests/*.js' 'tools/*.mjs' 'tools/*.js' \
  'package.json' 'package-lock.json' 'tsconfig*.json' 'pyproject.toml' 'uv.lock' \
  'eslint.config.mjs' 'knip.json' '.dependency-cruiser.control.cjs' '.dependency-cruiser.cjs' \
  'tools/lint.sh' 'tools/strict_gate_js.py' 'tools/felix-venv.sh'; \
  git ls-files --others --exclude-standard; } | head -n 1 )

# Tier 0, the environment (1 s): a checkout without node_modules (a new worktree) failed tsc, depcruise, knip and eslint at 4 s each, 5 of the
# 25 failed lint runs of 12-14 (#1022). node_modules becomes a copy-on-write CLONE of the keyed copy for this package-lock.json (tools/felix-venv.sh
# ensure-node: one `npm ci` per lock on this machine): instant, no space, and a later `npm install` here changes this checkout only, never the
# shared copy or another worktree (a link did: stewart-worktree-setup-traps). A directory that is there but lacks a tool is the checkout's own: it
# is told to `npm ci`, not replaced; a link a lane made works as it is.
if { [ -n "$all" ] || [ -n "$js_changed" ]; } && { [ ! -x node_modules/.bin/tsc ] || [ ! -x node_modules/.bin/eslint ] || [ ! -x node_modules/.bin/knip ] || [ ! -x node_modules/.bin/depcruise ]; }; then
  [ ! -e node_modules ] || [ -L node_modules ] || { echo "lint: node_modules here lacks a tool lint runs: run \`npm ci\` in $PWD, then lint again" >&2; exit 2; }
  echo "lint: node_modules is missing here: cloning the keyed copy for package-lock.json (tools/felix-venv.sh ensure-node)" >&2
  keyed=$(sh tools/felix-venv.sh ensure-node "$HOME/.cache/sp2-node" | tail -n 1) && [ -d "$keyed/node_modules" ] && {
    rm -rf node_modules
    cp -cR "$keyed/node_modules" node_modules 2>/dev/null || cp -R --reflink=auto "$keyed/node_modules" node_modules 2>/dev/null || cp -R "$keyed/node_modules" node_modules
  } && [ -x node_modules/.bin/tsc ] || {
    echo "lint: no node_modules for this checkout: run \`npm ci\` in $PWD, then lint again" >&2
    exit 2
  }
fi
if [ -e .venv ] && ! uv sync --check --frozen >/dev/null 2>&1; then  # (no .venv: `uv run` makes one; a lane copy has UV_PROJECT_ENVIRONMENT)
  echo "lint: .venv does not match uv.lock: run \`uv sync --frozen\` in $PWD, then lint again" >&2
  exit 2
fi

# tsc and the strict JS gate resolve the pages' "hwc/…" imports through .hwc-web (gitignored), a link to hwc's browser modules (`uv run hwc path web`):
# made only when a JS check will run, as it is theirs.
if [ -n "$all" ] || [ -n "$js_changed" ]; then
  ln -sfn "$(uv run hwc path web)" .hwc-web
fi

# Tier 1, seconds: the checks a small change breaks most (in the 12-14 census: complexity, type errors, formatting) and the cheap whole-repo ones.
step ruff uv run ruff check . --output-format concise
step ruff-format uv run ruff format --check .  # the whole repo is formatted (pyproject.toml [tool.ruff] line-length; swept once 2026-12-07, #158)
step baseline uv run python tools/baseline_guard.py  # empty by rule (tools/baseline_guard.py)
# function size and complexity: no new or grown function over CC 16 or 50 statements (format-invariant), radon cached per file by content (tools/complexity_gate.py, #162; tools/complexity_baseline.json only shrinks)
step complexity uv run python -I tools/complexity_gate.py
# every "only shrinks" allowance file, judged against BASE (not the tree that raised it): no new key, no raised count (tools/allowance_gate.py, audit-5)
step allowances uv run python -I tools/allowance_gate.py "$base"
step test_weaken uv run python -I tools/test_weaken_check.py "$base" HEAD  # CLAUDE.md §9: no weakened test without its trailer; refactors change no test
step regression uv run python -I tools/regression_test_check.py "$base" HEAD  # #156: a fix commit brings its test or a No-test trailer
step step-trailer uv run python -I tools/step_trailer_check.py "$base" HEAD  # rule 7: a cad/*.step change carries its Shapr3D-export:/Vendor-model: trailer (was CI-only)
# every type suppression names its rule and states its reason on the same line (tools/suppression_gate.py, #160; PGH003 covers the blanket form)
step suppression uv run python -I tools/suppression_gate.py
# every derived fixture is what its generator makes now (tools/regen.py): one line says to run `sh tools/regen.sh`
step regen uv run python -I tools/regen.py --check
step imports uv run lint-imports --no-cache  # the package layers (pyproject.toml [tool.importlinter])
if [ -n "$all" ] || [ -n "$js_changed" ]; then
  apart
  step depcruise npx --no-install depcruise --config .dependency-cruiser.control.cjs --output-type err web/main.js web/replay web/shared web/look web/control  # no import cycle under web/; control's window rules (.dependency-cruiser.control.cjs)
  step depcruise-agent node tools/depcruise_agent.mjs  # the read-only agent page takes no UI kit (.dependency-cruiser.cjs via the API, rule 6)
fi
pyfiles=$( { git diff --name-only --no-renames --diff-filter=ACMR "$base" -- '*.py'; git ls-files --others --exclude-standard -- '*.py'; } | sort -u | while read -r f; do [ -f "$f" ] && echo "$f"; done)
# the JS half (tools/strict_gate_js.py, #160): tsconfig.strict.json's listed web/ modules stay strict-clean and a changed web/ module
# that passes strict is listed there. The changed web/*.js, as above.
if [ -n "$all" ]; then
  step strict-js uv run python -I tools/strict_gate_js.py --all
elif [ -n "$js_changed" ]; then
  jsfiles=$( { git diff --name-only --no-renames --diff-filter=ACMR "$base" -- 'web/*.js'; git ls-files --others --exclude-standard -- 'web/*.js'; } | sort -u | while read -r f; do [ -f "$f" ] && echo "$f"; done)
  # shellcheck disable=SC2086 — paths in this repo have no spaces
  step strict-js uv run python -I tools/strict_gate_js.py $jsfiles
fi
if [ -n "$all" ] || [ -n "$js_changed" ]; then
  step tsc npx --no-install tsc -p tsconfig.json
  step knip npx --no-install knip --include exports,types,nsExports --no-progress  # no unused export under web/, tests/, tools/ (knip.json entries; knip 6.45.1, pinned in package.json)
  # web/ function-size gate (#163, ADR-0017: complexity 15 error, max-statements-per-line 1 error, 80-line warning; eslint.config.mjs)
  step eslint npx --no-install eslint web
fi
# firmware/g474 core and src function-size gate (#164, a ratchet: CCN 15 and 50 lines; firmware/g474/whitelizard.txt, whose list may only shrink)
step lizard uvx lizard==1.26.1 -W firmware/g474/whitelizard.txt firmware/g474/core firmware/g474/src -C 15 -L 50 -w
# rtcore/ Rust fmt + clippy gate when rtcore/ or a file of deploy/rtcore-inputs.txt changed (or --all); single sequential step avoids parallel rustup toolchain races
rs_inputs=$(grep -v -e '^#' -e '^$' deploy/rtcore-inputs.txt)  # the files outside rtcore/ the daemon's build reads (build key, this gate, rtcore.yml's paths)
# shellcheck disable=SC2086
rs_changed=$( { git diff --name-only --no-renames "$base" -- 'rtcore/**' $rs_inputs; git ls-files --others --exclude-standard -- 'rtcore/**' $rs_inputs; } | head -n 1)
if [ -f rtcore/Cargo.toml ] && { [ -n "$all" ] || [ -n "$rs_changed" ]; }; then
  apart
  # a node without cargo fails this gate with the fix (tools/rust_toolchain_check.sh, #1283): a skipped Rust gate is not a pass
  step rust sh tools/rust_gate.sh
fi
pt='env SP2_STAGED=1 uv run pytest -q -p no:cacheprovider'  # (SP2_STAGED: a gate's run is not an estimate sample, tests/conftest.py)
[ -n "${SP2_LINT_KEEP_GOING:-}" ] && [ -n "${SP2_LINT_AT_ONCE:-}" ] || settle

# Tier 2, the likely failures (in the 12-14 census: the repo rules 14 of 25, the types 10), which take the longest: the type check (1.3 GB alone) beside
# vulture (one core, 0.1 GB; a name is dead only if no file uses it, so it has no per-file part; it failed in none of those runs), then the rule tests.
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
step basedpyright stage_basedpyright  # (the biggest step: nothing heavy beside it)
# vulture: dead code at >= 80 % (pyproject [tool.vulture]; the whitelist is tools/vulture_whitelist.py, scanned as code)
step vulture uv run vulture
apart
# the repo-rule tests (see the header): source scans, run here so a push cannot skip them. ONE pytest process for all of them: the scans read
# each file's facts from the cache of tests/scanfacts.py (a file parsed once per content, ever), so a run parses what changed. A new machine has
# no such cache: 68 s there, and 28 s on four cores (12-25).
step rules $pt ${SP2_LINT_AT_ONCE:+-n 4 --dist loadfile} tests/test_jobdesk_guard.py tests/test_no_bare_python_hint.py tests/test_repo_rules.py tests/test_declared_scans.py tests/test_getattr_ratchet.py tests/test_handler_registry.py tests/test_private_reach_ratchet.py tests/test_session_stub_ratchet.py tests/test_stub_conformance.py tests/test_fake_names.py tests/test_import_cycles.py tests/test_entrypoints.py tests/test_lazy_imports.py tests/test_skip_rules.py tests/test_wallclock_rules.py tests/test_one_implementation.py tests/test_legs_retired.py tests/test_jitcache_guard.py tests/test_plan_ids.py tests/test_vendor_three.py tests/test_emu_child_imports.py tests/test_cli_machine_reads.py tests/test_agentbench_coverage.py tests/test_scanfacts.py tests/test_complexity_cache.py tests/test_rust_toolchain_check.py tests/test_rust_gate.py tests/test_test_weaken_check.py tests/test_python_runner_retired.py tests/test_regen.py tests/test_jobdesk_rules.py
# test_write_path_guard rescans host/** (66.6 s measured by jobdesk test, 12-21): too slow for every lint, so it runs only when the
# diff touches host/ -- its whole subject -- or under --all. $pyfiles is Tier 1's changed Python list.
if [ -n "$all" ] || printf '%s\n' "$pyfiles" | grep -q '^host/'; then
  step write-guard $pt tests/test_write_path_guard.py
fi
# hub-imports and real-imports: a fresh process imports the hub / the real modules and names what got loaded. They sat in Tier 1
# at ~10 s each and bounded it; in Tier 2 they run beside the rule tests, which are longer.
step hub-imports $pt tests/test_hub_startup_heavy_imports.py
step real-imports $pt tests/test_real_no_sim_imports.py
settle
[ -z "$failed" ] || { echo "lint: failed:$failed" >&2; exit 1; }
