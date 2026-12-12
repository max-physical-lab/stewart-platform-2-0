#!/bin/sh
# sh tools/test-one.sh <test file> [runner flags]: one test file with its own runner. `jobdesk test` (.jobdesk.toml) runs this once per file:
# tests/*.mjs go through tools/node-test.sh (hwc's resolver hook: plain `node --test` cannot find "hwc/"), everything else through pytest.
file=$1
[ -n "$file" ] || { echo "usage: sh tools/test-one.sh <test file> [flags]" >&2; exit 64; }
shift
case $file in
  *.mjs) exec sh "$(dirname "$0")/node-test.sh" "$@" "$file" ;;
  *) exec uv run pytest -q -p no:cacheprovider "$file" "$@" ;;
esac
