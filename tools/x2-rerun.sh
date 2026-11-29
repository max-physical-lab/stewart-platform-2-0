#!/bin/sh
# tools/x2-rerun.sh <lane> [<ref>]: after the stamp, rerun one lane's X2-blocked candidates on felix and print a pass/fail table.
#
# X2 is the stale-assets gate (balance/fresh.py check_fresh, run when a Plant is built; an emulator child trips it too). Until the stamp
# it blocks every test that builds a Plant, an emulator, a Live or a shadow, and conftest's ensure() refuses the whole run. After the
# stamp, rebase the lane onto the stamped main and run its list with the real conftest:
#
#   sh tools/x2-rerun.sh lane-e                  # the lane's tip, resolved now
#   sh tools/x2-rerun.sh lane-e <sha-or-ref>     # any commit (a rebased tip, a PR head)
#
# Lanes map to their branch (origin/<branch>, resolved at run time): p0, lane-a, lane-d, lane-d-p38, lane-e, lane-m0, lane-c, lane-cloud.
# The list is tools/x2_candidates.py at the resolved commit: tests whose body calls a Plant, World, emulator, Live, SimMachine or a
# shadow (a superset of the blocked ones; the table says which pass). Each run: a detached worktree at that commit (run.sh ships only
# committed trees), then
#   SP2_PLACE=felix sh tools/run.sh -m 2 4 sh -c '<pre> uv run pytest -q -rA -p no:cacheprovider <ids>'
# The table prints the commit it ran at. Exit 0 only when every listed test passed.
# lane-cloud runs the stage runner's delivery first (its delivery.json predates the assets).
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
lane=${1:-}
ref=${2:-}
case "$lane" in
  p0)         branch=origin/worktree-unify-u1-u3; label='P0 (worktree-unify-u1-u3)'; pre='' ;;
  lane-a)     branch=origin/p3-5b-cal-jobs; label='Lane A (p3-5b-cal-jobs)'; pre='' ;;
  lane-d)     branch=origin/lane-d-p24c; label='Lane D (lane-d-p24c)'; pre='' ;;
  lane-d-p38) branch=origin/p3-8-calibrate; label='Lane D (p3-8-calibrate)'; pre='' ;;
  lane-e)     branch=origin/lane-e-p210; label='Lane E (lane-e-p210)'; pre='' ;;
  lane-m0)    branch=origin/claude/busy-fermat-p35c; label='Lane M0-F (busy-fermat-p35c)'; pre='' ;;
  lane-c)     branch=origin/claude/p4-5-entrypoints; label='Lane C (p4-5-entrypoints)'; pre='' ;;
  m0f-p51)    branch=origin/m0f-p51-real; label='Lane M0-F (m0f-p51-real)'; pre=''
              extra_files='tests/test_real_emu.py tests/test_real_modes_emu.py tests/test_holdtap.py tests/test_calrecord_emu.py' ;;
  charuco)    branch=origin/lane-e-charuco; label='Lane E (lane-e-charuco, X32)'; pre=''
              extra_files='tests/test_emu_marks_e2e.py tests/test_calrecord_marks_emu.py tests/test_homing_emu.py tests/test_legmap_pose.py tests/test_calmarks.py tests/test_emumarkcam.py tests/test_posehold.py'
              extra_ids='tests/test_ident_sim.py::test_balance_holds_calibrate_the_machine tests/test_ident_sim.py::test_the_default_plan_through_the_driver_leaves_the_crank_zero_error_under_half_the_catch_tolerance tests/test_ident_sim.py::test_the_plan_and_the_camera_poses_are_inside_the_certified_motion_space' ;;
  lane-cloud) branch=origin/sd2-on-train; label='lane-cloud-hwc (sd2-on-train: SD10 + SD2)'
              pre='uv run python tools/stages.py exec delivery -- uv run python -m host.delivery; ' ;;
  *) echo "usage: sh tools/x2-rerun.sh {p0|lane-a|lane-d|lane-d-p38|lane-e|lane-m0|lane-c|lane-cloud|m0f-p51|charuco} [<sha-or-ref>]" >&2; exit 2 ;;
esac
target=${ref:-$branch}
extra_files=${extra_files:-}
extra_ids=${extra_ids:-}  # literal test ids the lane adds (X2-blocked tests named by the lane's session)
# the lane's extra commands (not pytest): one per line, `name|shell command`; each is a row of the table (PASSED on exit 0)
extra_cmd_lines() {
  case "$lane" in
    m0f-p51) cat <<'CMDS'
simhash-balance|uv run python -m vision.simhash --mode balance --camera sim
simhash-catch|uv run python -m vision.simhash --mode catch --camera sim
simhash-return|uv run python -m vision.simhash --mode return --camera sim
simhash-rally|uv run python -m vision.simhash --mode rally --camera sim
CMDS
    ;;
  esac
}
sha=$(git -C "$ROOT" rev-parse --verify --quiet "$target^{commit}") || { echo "x2-rerun: no commit $target (fetch first?)" >&2; exit 2; }
tmp=$(mktemp -d "${TMPDIR:-/tmp}/x2-rerun.XXXXXX") || exit 2
wt="$tmp/wt"
git -C "$ROOT" worktree add -q --detach "$wt" "$sha" || { echo "x2-rerun: cannot check out $sha" >&2; exit 2; }
# the list at this commit: the checkout running this script reads the commit's git objects (no sim stack, no felix; --no-project keeps uv from syncing)
( cd "$ROOT" && uv run --no-project python tools/x2_candidates.py "$sha" ) > "$tmp/ids.list" || { echo "x2-rerun: cannot list candidates at $sha" >&2; git -C "$ROOT" worktree remove --force "$wt"; exit 2; }
[ -n "$extra_ids" ] && printf '%s\n' $extra_ids >> "$tmp/ids.list"
if [ -n "$extra_files" ]; then  # the lane's extra test files: every test in them joins the list (a superset of the blocked ones)
  ( cd "$ROOT" && uv run --no-project python tools/x2_candidates.py "$sha" --all $extra_files ) >> "$tmp/ids.list"
  sort -u "$tmp/ids.list" -o "$tmp/ids.list"
fi
n=$(wc -l < "$tmp/ids.list" | tr -d ' ')
echo "x2-rerun: $label at $sha: $n candidate tests on felix (log: $tmp/run.log)"
ids=$(tr '\n' ' ' < "$tmp/ids.list")
( cd "$wt" && SP2_PLACE=felix sh tools/run.sh -m 2 4 sh -c "${pre}uv run pytest -q -rA -p no:cacheprovider $ids" ) > "$tmp/run.log" 2>&1
grep -oE '(PASSED|FAILED|ERROR) [^ ]+::[^ ]+' "$tmp/run.log" | awk '{ if (!($2 in s) || $1 != "PASSED") s[$2] = $1 } END { for (k in s) print k "\t" s[k] }' | sort > "$tmp/res.tsv"
awk -F'\t' 'NR == FNR { s[$1] = $2; next } { print ($1 in s ? s[$1] : "NOT-RUN") "\t" $1 }' "$tmp/res.tsv" "$tmp/ids.list" > "$tmp/table.tsv"
cmds=$(extra_cmd_lines)
if [ -n "$cmds" ]; then  # the extra commands, one felix run; each exit code is a row
  body=$(printf '%s\n' "$cmds" | while IFS='|' read -r name cmd; do printf '%s; echo "CMDRC %s $?"; ' "$cmd" "$name"; done)
  ( cd "$wt" && SP2_PLACE=felix sh tools/run.sh -m 2 4 sh -c "${pre}$body" ) > "$tmp/cmds.log" 2>&1
  grep -oE 'CMDRC [^ ]+ [0-9]+' "$tmp/cmds.log" | awk '{ print ($3 == 0 ? "PASSED" : "FAILED") "\tcommand " $2 " (exit " $3 ")" }' >> "$tmp/table.tsv"
fi
echo "--- $label at $sha: pass/fail per test ---"
cat "$tmp/table.tsv"
echo "--- $label at $sha: counts ---"
cut -f1 "$tmp/table.tsv" | sort | uniq -c
git -C "$ROOT" worktree remove --force "$wt" 2>/dev/null
bad=$(grep -vc '^PASSED' "$tmp/table.tsv")
[ "$bad" -eq 0 ]
