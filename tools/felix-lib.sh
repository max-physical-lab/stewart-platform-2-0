# Sourced (`. tools/felix-lib.sh`, not run) by tools/felix-run.sh and tools/felix-gc.sh:
# what a throwaway checkout on felix needs of
# its script. The caller sets $tool (its name, for warnings) and, for
# felix_hold / felix_cleanup, $id (<sha>-<pid>) and $run ($run_marker$id, from tools/lane-lib.sh).
# The hosts: deploy/endpoints.json (the one table; no fallback here, or there would be two). Also the ssh to them: ssh_ below.
endpoints=${here:-$(dirname "$0")}/../deploy/endpoints.json
command -v jq >/dev/null 2>&1 && [ -r "$endpoints" ] || { echo "${tool:-felix}: needs jq and $endpoints (the host table)" >&2; exit 2; }
felix=$(jq -r .hosts.felix.ssh "$endpoints") oscar=$(jq -r .hosts.oscar.ssh "$endpoints")
. "${here:-$(dirname "$0")}/lane-lib.sh"  # run_marker, the one spelling of the run worktree's path
repo=project/max-physical-lab/stewart-platform-2-0
# The Mac a run goes to: felix, or oscar (SP2_REMOTE=oscar: tools/run.sh sends a job there from felix when oscar has the room; it may be asleep,
# and its main checkout is a person's working copy: felix-run never fast-forwards it). Everything below says "felix" for the default.
target_name=${SP2_REMOTE:-felix}
case $target_name in
  felix) target=$felix ;;
  oscar) target=$oscar ;;
  *) echo "${tool:-felix}: SP2_REMOTE is felix or oscar, not '$target_name'" >&2; exit 2 ;;
esac

# ssh_ [host] …: ssh with the batch options; $ssh_timeout (default 10) is the connect timeout in seconds (where.sh asks 4).
ssh_() { ssh -o BatchMode=yes -o ConnectTimeout="${ssh_timeout:-10}" -o ServerAliveInterval=30 -o ServerAliveCountMax=6 "$@"; }
q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }  # one shell word, quotes and all

# felix_hold: /tmp/sp2-lock-$id stays locked on felix from now until this shell
# ends, however it ends. The lock lives in an ssh session whose stdin is a fifo
# only this shell (fd 9, and the children that inherit it) holds open: when they
# are all gone the session reads EOF and lockf lets go. tools/felix-gc.sh reads
# the lock — a run is live from here to its cleanup, including the gaps between
# its ssh sessions (checkout, tar, copy-back) where no process has $run in its
# command line. Returns once the lock is held.
felix_hold() {
  _fifo=$(mktemp -u "${TMPDIR:-/tmp}/sp2-hold.XXXXXX") && mkfifo "$_fifo" || return 1
  : >"$_fifo.out"
  # No -k: lockf removes the lock file when the session ends.
  ssh_ "$target" "lockf /tmp/sp2-lock-$id sh -c 'echo held; exec cat >/dev/null'" <"$_fifo" >"$_fifo.out" &
  _holder=$!
  exec 9>"$_fifo"  # opens once the ssh above has opened its end
  rm -f "$_fifo"
  _i=0
  until grep -qx held "$_fifo.out"; do
    if ! kill -0 "$_holder" 2>/dev/null || [ "$_i" -ge 100 ]; then
      echo "$tool: could not lock /tmp/sp2-lock-$id on felix (felix down?)" >&2
      rm -f "$_fifo.out"
      return 1
    fi
    _i=$((_i + 1)); sleep 0.2
  done
  rm -f "$_fifo.out"
}

# felix_cleanup: stop the run's whole process group on felix (its ssh session:
# the children's command lines do not hold $run — pytest, lockf's; not the
# cleanup's own group, which holds it too), then remove its worktree and refs.
# The pattern ends at the run's path: a pid that is another's prefix is not
# matched. A group already gone is not a failure. ps pads a pgid with spaces
# (`ps -o pgid= -p 901` prints "  901"): stripped, or `kill -- -  901` fails.
# A failed cleanup says so (tools/felix-gc.sh sweeps what it left).
_cleanup_sh=$(cat <<'EOF'
run=$1 id=$2 repo=$3 rc=0
own=$(ps -o pgid= -p $$ | tr -d ' ')
for g in $(for p in $(pgrep -f "$run(/| |\$)"); do ps -o pgid= -p "$p"; done | tr -d ' ' | sort -u); do
  [ "$g" != "$own" ] || continue
  kill -- "-$g" 2>/dev/null || ! kill -s 0 -- "-$g" 2>/dev/null || rc=1
done
cd ~/"$repo" || exit 1
{ [ ! -e "$run" ] || git worktree remove --force "$run"; } || rc=1
git for-each-ref --format='%(refname)' "refs/runs/$id" | xargs -n1 git update-ref -d || rc=1
exit $rc
EOF
)
felix_cleanup() {
  ssh_ "$target" "sh -c $(q "$_cleanup_sh") sh $(q "$run") $(q "$id") $(q "$repo")" >/dev/null 2>&1 \
    || echo "$tool: cleanup of $run / refs/runs/$id on felix failed (felix down?); tools/felix-gc.sh sweeps it" >&2
}
