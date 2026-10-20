# Sourced (bash) by tools/cloud-up.sh after cloud-lib.sh: nobody stops the warm box under work that is using it.
# 2026-10-20: a session stopped the lane box while a batch had 4 jobs on it; they died (exit 255), and every job
# after them failed too. `cloud-up.sh --down|--terminate` therefore REFUSES while
#   - a cloud-batch run on this machine is alive (design/out/cloud/batch-*/status rewritten within 120 s with running or
#     queued jobs, or a queue .run file whose pid lives), in this checkout or the main one, or
#   - the box says it is busy (tools/cloud-job.sh `busy`): an active sp2-job-* unit, a process in ~/jobs, or a fresh
#     lease (a batch run renews ~/lease/<name> every minute: the gaps between its jobs count as work).
# --force overrides. Only a batch run's own end passes without it: --batch-finish <lease name> (it drops its lease and is
# not refused by its own status; any other job, batch or lease still refuses). Agents and sessions never stop the box.
# An unreachable box cannot say it is busy: the local check alone decides (a hung box must stay stoppable).

cloud_busy_local() {  # prints why and returns 0 when a batch run here is alive. Roots: SP2_GUARD_ROOTS (tests), else this checkout and the main one
  local top main roots r f pid bd s
  roots=${SP2_GUARD_ROOTS:-}
  if [ -z "$roots" ]; then
    top=$(git rev-parse --show-toplevel 2>/dev/null) || return 1
    main=$(cd "$(git rev-parse --git-common-dir)/.." 2>/dev/null && pwd) || main=$top
    roots="$top $main"
  fi
  for r in $roots; do
    for f in "$r"/design/out/cloud/batch-*/status; do
      [ -f "$f" ] && [ "$(mtime_age "$f")" -lt 120 ] || continue
      s=$(cat "$f")
      case $s in *"running=0 "*"queued=0 "*) ;; *) echo "a cloud-batch run is in progress ($f: $s)"; return 0 ;; esac
    done
  done
  local -a runs=()
  for r in $roots; do runs+=("$r/design/out/cloud-queue.tsv.run"); done
  [ -z "${SP2_BATCH_QUEUE:-}" ] || runs+=("$SP2_BATCH_QUEUE.run")  # (`cloud-batch run` writes "<pid> <batch dir>" there while it lives)
  for f in "${runs[@]}"; do
    pid= bd=; read -r pid bd < "$f" 2>/dev/null || continue
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "a cloud-batch run is alive (pid $pid, $bd)"; return 0; fi
  done
  return 1
}

# cloud_busy_box <ip>: prints what keeps the box busy and returns 0; 1 free; 2 the box did not answer
cloud_busy_box() {
  local out rc=0
  out=$(CLOUD_CT=5 ssh_ "ubuntu@$1" "sh -s -- busy x" < "$here/cloud-job.sh" 2>/dev/null) || rc=$?
  case $rc in 0) printf '%s\n' "$out" | head -3 | tr '\n' ';'; echo; return 0 ;; 1) return 1 ;; *) return 2 ;; esac
}

# cloud_lease <ip> <name> [release]: hold the box (a lease file the idle watchdog and `busy` count) or drop the hold
cloud_lease() {
  case $2 in ''|*[!A-Za-z0-9._-]*) echo "$tool: a lease name is letters, digits . _ -" >&2; return 2 ;; esac
  ssh_ "ubuntu@$1" "sh -s -- ${3:-lease} $2" < "$here/cloud-job.sh" 2>/dev/null
}

# cloud_may_stop <ip> [finish lease name]: 0 = stop it; else prints the refusal (exit status 3 for the caller)
cloud_may_stop() {
  local why rc=0
  if [ -n "${2:-}" ]; then cloud_lease "$1" "$2" release || :
  elif why=$(cloud_busy_local); then echo "$why"; return 1; fi
  [ -n "$1" ] && [ "$1" != None ] || return 0
  cloud_open_door 2>/dev/null || :
  why=$(cloud_busy_box "$1") || rc=$?
  case $rc in
    0) echo "the box is busy: $why"; return 1 ;;
    2) echo "$tool: could not ask the box whether it is busy (ssh failed); going by the local check" >&2 ;;
  esac
  return 0
}
