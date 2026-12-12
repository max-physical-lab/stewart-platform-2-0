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
    uv run pytest -q -p no:cacheprovider "$file" "$@"
    rc=$?
    [ $rc = 5 ] || exit $rc
    # 5: the default tier selected nothing. The file was asked for by name, so its slow tests run; timing tests keep to the timing lane (#507)
    echo "test-one: $file has no test in the default tier: running its slow ones" >&2
    uv run pytest -q -p no:cacheprovider -m 'slow and not timing' "$file" "$@"
    rc=$?
    [ $rc != 5 ] || echo "test-one: $file has no slow test either: if it holds timing tests, \`sh tools/rtf.sh uv run pytest -m timing $file\` (oscar, alone)" >&2
    exit $rc ;;
esac
