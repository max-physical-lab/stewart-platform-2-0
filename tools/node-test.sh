#!/bin/sh
# sh tools/node-test.sh [node --test flags] tests/<files>: node --test with hwc's resolver hook, which maps the pages'
# importmap entry "hwc/" (hw-console's browser modules: hwc/shared/…, hwc/look/…) for node. `uv run hwc path resolver`
# prints the hook's file (the installed hwc package). The hook is inherited by the test files' child processes.
cd "$(dirname "$0")/.." || exit 2
resolver=$(uv run hwc path resolver) || exit
export HWC_WEB=$(dirname "$resolver")  # the hwc web directory, for tests that read its files (css_tokens)
exec node --import "$resolver" --test --test-timeout=120000 "$@"  # ms per test: a hang fails, it does not hold a gate
