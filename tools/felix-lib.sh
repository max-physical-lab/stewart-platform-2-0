# Sourced (`. tools/felix-lib.sh`, not run) by tools/felix-run.sh, tools/felix-gc.sh, and tools/assets-pull.sh: what a throwaway
# checkout on another Mac needs of its script. The caller sets $tool (its name, for warnings) and, for felix_hold / felix_cleanup, $id
# (<sha>-<pid>) and $run ($run_marker$id, from tools/lane-lib.sh). hw-console's hwc/ops/sh/remote-lib.sh does the work over deploy/ops.json (the
# hosts: the one table, no fallback here); this file names it in this project's words:
#   $felix, $oscar  the Macs' ssh addresses             $target_name, $target  the Mac a run goes to (SP2_REMOTE, else the table's primary: felix)
#   $repo           the main checkout under their $HOME  ssh_ [host] ..., q <string>   the batch ssh and one shell word
#   felix_hold      /tmp/sp2-lock-$id stays locked on the target until this shell ends   felix_cleanup  the run's groups, worktree and refs on it
here=${here:-$(dirname "$0")}
command -v sp2_hwc_ops >/dev/null 2>&1 || . "$here/plat.sh" || exit 2
# A compute node of jobdesk's host table (~/.config/jobdesk/hosts.json: `jobdesk node list`) is not a host of this project's ops table
# (deploy/ops.json: the Macs the services run on). SP2_REMOTE naming one adds its ssh address to a copy of the table, so the one
# remote-lib works for it; the addresses of the nodes stay in the one place that owns them.
if [ -n "${SP2_REMOTE:-}" ] && [ -n "${HWC_OPS_FILE:-}" ] && ! jq -e --arg h "$SP2_REMOTE" '.hosts[$h]' "$HWC_OPS_FILE" >/dev/null 2>&1; then
  _node=$("$HOME/.local/bin/jobdesk" node ssh "$SP2_REMOTE") || { echo "sp2: SP2_REMOTE=$SP2_REMOTE is neither in deploy/ops.json nor a jobdesk node (jobdesk node list)" >&2; exit 2; }
  _ops=${TMPDIR:-/tmp}/sp2-ops-$SP2_REMOTE-$$.json
  jq --arg h "$SP2_REMOTE" --arg a "$_node" '.hosts[$h] = {ssh: $a}' "$HWC_OPS_FILE" >"$_ops" && HWC_OPS_FILE=$_ops && export HWC_OPS_FILE
fi
. "$HWC_OPS_SH/remote-lib.sh"
felix=$(ops_ssh felix) oscar=$(ops_ssh oscar)
. "$here/lane-lib.sh"  # run_marker, the one spelling of the run worktree's path
felix_hold() { remote_hold "$@"; }
felix_cleanup() { remote_cleanup "$@"; }
