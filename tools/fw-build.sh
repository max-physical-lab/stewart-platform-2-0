#!/bin/sh
# npm run fw:build (#521): every G474 environment in firmware/g474/platformio.ini, then the production image's result on a line of its own,
# so a failing trace image does not hide the production one. The exit status is the build's: any failing environment exits 1,
# except the gimbal's (canable2, another machine's board: its result has its own line and does not hold up the Stewart's).
set -u
log=$(mktemp "${TMPDIR:-/tmp}/fw-build.XXXXXX") || exit 1
sh tools/pio.sh run -d firmware/g474 >"$log" 2>&1
rc=$?
cat "$log"
prod=$(awk '$1 == "drg_st10" && NF >= 2 { print $2; exit }' "$log")
echo "production drg_st10: ${prod:-NOT BUILT}"
gimbal=$(awk '$1 == "canable2" && NF >= 2 { print $2; exit }' "$log")
echo "gimbal canable2: ${gimbal:-NOT BUILT}"
if [ "$gimbal" = FAILED ] && [ "$prod" = SUCCESS ] && ! grep -Eq '^drg_[a-z0-9_]+ +FAILED' "$log"; then rc=0; fi
rm -f "$log"
exit $rc
