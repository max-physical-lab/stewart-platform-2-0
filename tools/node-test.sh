#!/bin/sh
# sh tools/node-test.sh [node --test flags] tests/<files>: node --test with hwc's resolver hook, which maps the pages'
# importmap entry "hwc/" (hw-console's browser modules: hwc/shared/…, hwc/look/…) for node. `uv run hwc path resolver`
# prints the hook's file (the installed hwc package). The hook is inherited by the test files' child processes.
cd "$(dirname "$0")/.." || exit 2
resolver=$(uv run hwc path resolver) || exit
# the verb rows the pages get in the host's hello, for the page tests; renamed into place: several runs share one checkout
rows=tests/verb_rows.json
uv run python -m tests.page_rows >"$rows.$$" && mv -f "$rows.$$" "$rows" || { rm -f "$rows.$$"; exit 2; }
export HWC_WEB=$(dirname "$resolver")  # the hwc web directory, for tests that read its files (css_tokens)
node --import "$resolver" --test --test-timeout=120000 "$@"  # ms per test: a hang fails, it does not hold a gate
rc=$?
# (a new worktree has no node_modules: the failure above then names a package, not what to run: #779)
[ "$rc" = 0 ] || [ -e node_modules ] || echo "node-test: this checkout has no node_modules: run \`npm run bootstrap\`" >&2
exit "$rc"
