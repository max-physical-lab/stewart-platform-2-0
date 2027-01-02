#!/bin/sh
# npm run fw:build (#521): every G474 environment in firmware/g474/platformio.ini, then the production image's result on a line of its own,
# so a failing trace image does not hide the production one. The exit status is the build's: any failing environment exits 1,.
set -u
log=$(mktemp "${TMPDIR:-/tmp}/fw-build.XXXXXX") || exit 1
sh tools/pio.sh run -d firmware/g474 >"$log" 2>&1
rc=$?
cat "$log"
prod=$(awk '$1 == "drg_st10" && NF >= 2 { print $2; exit }' "$log")
echo "production drg_st10: ${prod:-NOT BUILT}"
rm -f "$log"
exit $rc
