#!/bin/sh
# The cloud budget: a manual cap on the estimated spend since the budget's start (user 2026-10-20: no daily reset; raised by hand).
#   sh tools/cloud-budget.sh              the spend, the cap and what is left
#   sh tools/cloud-budget.sh set <$>      a new cap; the start stays (raising 30 → 50 allows $20 more)
#   sh tools/cloud-budget.sh start <$>    a new period from now with this cap (the spend before it no longer counts)
# The file is $CLOUD_STATE/budget ("<cap> <since epoch>", tools/cloud-state.sh); every start of a box checks it (cloud_budget_ok).
here=$(cd "$(dirname "$0")" && pwd)
exec bash -c '
. "$1/cloud-state.sh"
f=$CLOUD_STATE/budget
num() { case $1 in ""|*[!0-9.]*|.|*.*.*) echo "cloud-budget: want dollars, got \"$1\"" >&2; exit 2 ;; esac; }
case ${2:-} in
  "") ;;
  set) num "${3:-}"; echo "$3 $CLOUD_CAP_SINCE" > "$f.new" && mv "$f.new" "$f"; CLOUD_CAP=$3 ;;
  start) num "${3:-}"; CLOUD_CAP_SINCE=$(date +%s); echo "$3 $CLOUD_CAP_SINCE" > "$f.new" && mv "$f.new" "$f"; CLOUD_CAP=$3 ;;
  *) echo "usage: sh tools/cloud-budget.sh [set <\$> | start <\$>]" >&2; exit 2 ;;
esac
s=$(cloud_spent)
when="today (no budget start set)"; [ "$CLOUD_CAP_SINCE" -gt 0 ] && when=$(perl -MPOSIX -e "print strftime(q(%Y-%m-%d %H:%M), localtime($CLOUD_CAP_SINCE))")
awk -v s="$s" -v b="$CLOUD_CAP" -v w="$when" "BEGIN { printf \"cloud budget: \$%.2f of \$%s spent since %s, \$%.2f left\n\", s, b, w, b - s }"
' sh "$here" "$@"
