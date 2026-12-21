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
    # One startup: -m 'not timing' overrides pyproject's addopts ('not slow and not timing'), so the default and slow tiers run
    # together (#1740: the one tier definition every runner states). rc 5 (nothing selected) passes through as the nothing-ran
    # verdict, with the repair in the message: a green task must never mean zero tests ran (#1714). Timing tests are only
    # collected here, never run -- a verdict from a shared machine is not an --alone run (#507); they run through
    # [task.timing] in .jobdesk.toml (`jobdesk timing`), on a Mac (#736). A file with no test in any tier exits with the
    # collect-only probe's own rc (5, or 2 on a collection error).
    uv run pytest -q -p no:cacheprovider -m 'not timing' "$file" "$@"
    rc=$?
    [ $rc = 5 ] || exit $rc
    uv run pytest -q -p no:cacheprovider --collect-only -m timing "$file" "$@" >/dev/null
    prc=$?
    if [ $prc = 0 ]; then
      echo "test-one: $file ran nothing in the default or slow tier: it has only timing tests, which run via jobdesk timing $file (nightly timing lane, #736)" >&2
      exit 5
    fi
    echo "test-one: $file ran nothing in any tier (timing collect-only exit $prc): fix: give $file a default-tier test, mark its tests timing, or name a file that has tests" >&2
    exit $prc ;;
esac
