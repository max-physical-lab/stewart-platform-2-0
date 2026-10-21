#!/bin/sh
# The cloud budget: a manual cap on the TOTAL the cloud has cost (user 2026-10-20: raised by hand; 2026-10-21: the total, everything
# counted, no notion of time). The total is what AWS billed plus the not-yet-billed tail (tools/cloud-bill.sh).
#   sh tools/cloud-budget.sh              the total, the cap and what is left (asks Cost Explorer when its cache is > 6 h old)
#   sh tools/cloud-budget.sh set <$>      a new cap
#   sh tools/cloud-budget.sh refresh      ask Cost Explorer now
# The file is $CLOUD_STATE/budget ("<cap>", tools/cloud-state.sh); every start of a box checks it (cloud_budget_ok).
here=$(cd "$(dirname "$0")" && pwd)
exec bash -c '
. "$1/cloud-state.sh"
f=$CLOUD_STATE/budget
num() { case $1 in ""|*[!0-9.]*|.|*.*.*) echo "cloud-budget: want dollars, got \"$1\"" >&2; exit 2 ;; esac; }
case ${2:-} in
  "") ;;
  set) num "${3:-}"; echo "$3" > "$f.new" && mv "$f.new" "$f"; CLOUD_CAP=$3 ;;
  refresh) cloud_bill_refresh || echo "cloud-budget: Cost Explorer did not answer; the cache stays" >&2 ;;
  *) echo "usage: sh tools/cloud-budget.sh [set <\$> | refresh]" >&2; exit 2 ;;
esac
s=$(cloud_spent)
read -r b _ 2>/dev/null < "$CLOUD_STATE/billed" || b=
awk -v s="$s" -v c="$CLOUD_CAP" -v b="$b" "BEGIN { printf \"cloud budget: \$%.2f of \$%s spent in all, \$%.2f left%s\n\", s, c, c - s, (b != \"\" ? sprintf(\" (AWS billed \$%.2f before yesterday; since then the ledger)\", b) : \" (no bill yet: the ledger alone)\") }"
' sh "$here" "$@"
