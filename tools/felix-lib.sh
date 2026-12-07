# Sourced (`. tools/felix-lib.sh`, not run) by tools/felix-run.sh, tools/felix-gc.sh, tools/assets-pull.sh and tools/where.sh: what a throwaway
# checkout on another Mac needs of its script. The caller sets $tool (its name, for warnings) and, for felix_hold / felix_cleanup, $id
# (<sha>-<pid>) and $run ($run_marker$id, from tools/lane-lib.sh). hw-console's hwc/ops/sh/remote-lib.sh does the work over deploy/ops.json (the
# hosts: the one table, no fallback here); this file names it in this project's words:
#   $felix, $oscar  the Macs' ssh addresses             $target_name, $target  the Mac a run goes to (SP2_REMOTE, else the table's primary: felix)
#   $repo           the main checkout under their $HOME  ssh_ [host] ..., q <string>   the batch ssh and one shell word
#   felix_hold      /tmp/sp2-lock-$id stays locked on the target until this shell ends   felix_cleanup  the run's groups, worktree and refs on it
here=${here:-$(dirname "$0")}
command -v sp2_hwc_ops >/dev/null 2>&1 || . "$here/plat.sh" || exit 2
. "$HWC_OPS_SH/remote-lib.sh"
felix=$(ops_ssh felix) oscar=$(ops_ssh oscar)
. "$here/lane-lib.sh"  # run_marker, the one spelling of the run worktree's path
felix_hold() { remote_hold "$@"; }
felix_cleanup() { remote_cleanup "$@"; }
