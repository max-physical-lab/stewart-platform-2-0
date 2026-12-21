#!/bin/sh
# sh tools/test-one.sh <test file> [runner flags]: one test file with its own runner. `jobdesk test` (.jobdesk.toml) runs this once per file:
# tests/*.mjs go through tools/node-test.sh (hwc's resolver hook: plain `node --test` cannot find "hwc/"), everything else through pytest.
file=$1
[ -n "$file" ] || { echo "usage: sh tools/test-one.sh <test file> [flags]" >&2; exit 64; }
shift
case $file in
  # the theme sweep hovers and focuses every control of four pages in two themes (193 s on felix): node-test.sh's 120 s cap cut it off
  *tests/browser/themecheck.mjs) exec sh "$(dirname "$0")/node-test.sh" --test-timeout=600000 "$@" "$file" ;;
  *.mjs) exec sh "$(dirname "$0")/node-test.sh" "$@" "$file" ;;
  *)
    # One startup: -m 'not timing' overrides pyproject's addopts ('not slow and not timing', verified by collect-only probe), so the
    # default and slow tiers run together. rc 5 (nothing selected) means timing tests only, or none: timing tests are only collected
    # here, never run -- a verdict from a shared machine is not an --alone run (#507); the nightly runs them through [task.timing]
    # in .jobdesk.toml, on a Mac (#736). A file with no test in any tier stays 5 (the collect-only run's own rc).
    uv run pytest -q -p no:cacheprovider -m 'not timing' "$file" "$@"
    rc=$?
    [ $rc = 5 ] || exit $rc
    uv run pytest -q -p no:cacheprovider --collect-only -m timing "$file" "$@" >/dev/null || exit $?
    echo "test-one: $file has no default or slow test: its timing tests run in the nightly timing lane (#736)" >&2
    exit 0 ;;
esac
