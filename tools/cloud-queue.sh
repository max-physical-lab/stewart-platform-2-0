# Sourced (bash) by tools/cloud-batch.sh: the queue as an APPEND-ONLY JOURNAL ($J = ${Q%.tsv}.journal), one tab-separated event a
# line, written only under the queue lock. Nothing is ever edited in place (hand edits of the old tsv raced the runner and lost
# the done rows of three jobs): the state is the replay of the events, so an add, a cancel and the runner's done cannot overwrite
# one another, and ids (highest ever + 1) are never reused.
#   <ts> add     <id> <owner> <sha> <n> <est_min> <paths|-> <cmd> <dir> <prio 0-9> <mem GB|-> <asset hash|->
#   <ts> cancel  <id>            <ts> hold <id>         <ts> release <id>        <ts> prio <id> <0-9>
#   <ts> start   <id>            <ts> done <id> <exit> <wall s> <status>        (the runner's; a killed job gets no done: it stays queued)
# Priorities: gate 3 > urgent 2 > normal 1 > filler 0. A tsv queue left by the old tools is imported once (q_import_legacy).
# Expects from the caller: $Q $D $J $TAB $top $here, bnow (cloud-batch-lib.sh).

q_lock() {  # mkdir is atomic everywhere. A lock older than 60 s is a dead holder's; taking it over is serialized by a second, short-lived
  # lock (.take) inside which the age is looked at AGAIN: a waiter that saw the old lock must not remove the fresh one another waiter just made
  local i=0
  until mkdir "$Q.lock" 2>/dev/null; do
    if [ "$(mtime_age "$Q.lock")" -ge 60 ] && mkdir "$Q.lock.take" 2>/dev/null; then
      [ "$(mtime_age "$Q.lock")" -lt 60 ] || rmdir "$Q.lock" 2>/dev/null || :
      rmdir "$Q.lock.take" 2>/dev/null || :
      continue
    fi
    [ "$(mtime_age "$Q.lock.take")" -lt 10 ] || rmdir "$Q.lock.take" 2>/dev/null || :  # (a takeover that died)
    i=$((i + 1)); [ $i -lt 200 ] || { echo "cloud-batch: queue lock stuck ($Q.lock)" >&2; exit 1; }
    sleep 0.05
  done
}
q_unlock() { rmdir "$Q.lock" 2>/dev/null || :; }

prio_num() { case $1 in gate) echo 3 ;; urgent) echo 2 ;; normal) echo 1 ;; filler) echo 0 ;; [0-9]) echo "$1" ;; *) return 1 ;; esac; }
prio_name() { case $1 in 3) echo gate ;; 2) echo urgent ;; 1) echo normal ;; 0) echo filler ;; *) echo "$1" ;; esac; }

j_emit() {  # j_emit <op> <fields…>: one event, now (the caller holds the lock)
  local IFS=$TAB
  printf '%s\n' "$(bnow)${TAB}$*" >> "$J"
}

q_legacy_live() {  # 0: an old-format runner may still be reading the tsv files: its $Q.run names a live pid, or some batch's status was written within 120 s
  local pid= bd f
  { read -r pid bd < "$Q.run"; } 2>/dev/null || :
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then return 0; fi
  for f in "${SP2_BATCH_OUT:-$top/design/out/cloud}"/batch-*/status; do
    [ -f "$f" ] && [ "$(mtime_age "$f")" -lt 120 ] && return 0
  done
  return 1
}

q_import_legacy() {  # rows a tsv queue still holds (the old tools; a hand-made file) become add (+ done) events, once
  # Not while an old runner may be live (it owns those files: it rewrites the done file and takes rows off the queue file). A journal id
  # an imported row collides with gets a new id (q_replay merges by id). The events and an `import <checksum>` marker go in with ONE
  # append, so a crash before the files are moved aside imports nothing twice.
  [ -s "$Q" ] || [ -s "$D" ] || return 0
  q_legacy_live && return 0
  q_lock
  if [ -s "$Q" ] || [ -s "$D" ]; then  # (looked at again under the lock)
    local sum mx used tmp qf=/dev/null df=/dev/null
    [ ! -s "$Q" ] || qf=$Q
    [ ! -s "$D" ] || df=$D
    sum=$(cat "$qf" "$df" | cksum | cut -d' ' -f1)
    if ! awk -F'\t' -v s="$sum" '$2 == "import" && $3 == s { f = 1 } END { exit !f }' "$J" 2>/dev/null; then
      used=$(mktemp "${TMPDIR:-/tmp}/sp2-used.XXXXXX")
      awk -F'\t' '$2 == "add" { print $3 }' "$J" > "$used" 2>/dev/null || :
      mx=$({ awk -F'\t' '$2 == "add" { print $3 }' "$J" 2>/dev/null || :; cut -f1 "$qf" "$df"; } \
        | awk '{ sub(/^j/, ""); if ($0 ~ /^[0-9]+$/ && $0 + 0 > m) m = $0 + 0 } END { print m + 0 }')
      tmp=$(mktemp "${TMPDIR:-/tmp}/sp2-import.XXXXXX")
      awk -F'\t' -v OFS='\t' -v dir="$top" -v mx="$mx" -v used="$used" -v dfile="$df" '
        BEGIN { while ((getline line < used) > 0) seen[line] = 1 }
        /^#/ || !NF { next }
        { id = $1; if (id in seen) id = "j" ++mx
          seen[id] = 1
          print 0, "add", id, $2, $3, $4, $5, ($6 == "" ? "-" : $6), $7, ($8 == "" ? dir : $8), 1, "-", "-"
          if (FILENAME == dfile) print 0, "done", id, $9, $10, $11 }' "$qf" "$df" > "$tmp"
      printf '0\timport\t%s\n' "$sum" >> "$tmp"
      cat "$tmp" >> "$J"; rm -f "$tmp" "$used"
    fi
    [ ! -e "$Q" ] || cat "$Q" >> "$Q.imported"; [ ! -e "$D" ] || cat "$D" >> "$D.imported"
    rm -f "$Q" "$D"
  fi
  q_unlock
}

q_replay() {  # q_replay pending|all|done: the journal as the state it adds up to
  # pending: seq id owner sha n est paths cmd dir prio mem ah held added-ts   (not cancelled or done; all: with the held ones)
  # done:    id owner sha n est paths cmd dir exit wall status
  [ -f "$J" ] || return 0
  awk -F'\t' -v OFS='\t' -v mode="$1" '
    $2 == "add" { id = $3; if (!(id in seq)) { seq[id] = ++n; order[n] = id } for (i = 4; i <= 13; i++) f[id, i] = $i; at[id] = $1 }
    $2 == "cancel" { if (gone[$3] == "") gone[$3] = "cancel" }
    $2 == "done" { gone[$3] = "done"; rc[$3] = $4; wall[$3] = $5; st[$3] = $6 }
    $2 == "hold" { held[$3] = 1 } $2 == "release" { held[$3] = 0 } $2 == "prio" { pr[$3] = $4 }
    END { for (k = 1; k <= n; k++) { id = order[k]
      if (mode == "done") { if (gone[id] == "done") print id, f[id, 4], f[id, 5], f[id, 6], f[id, 7], f[id, 8], f[id, 9], f[id, 10], rc[id], wall[id], st[id]; continue }
      if (gone[id] != "" || (mode == "pending" && held[id])) continue
      print k, id, f[id, 4], f[id, 5], f[id, 6], f[id, 7], f[id, 8], f[id, 9], f[id, 10], (id in pr) ? pr[id] : f[id, 11], f[id, 12], f[id, 13], held[id] + 0, at[id] } }' "$J"
}

jobs_lpt() {  # the runnable jobs, "id owner sha n est paths cmd dir prio mem ah added-ts": highest priority first, then longest estimate, then queue order
  q_replay pending | sort -t"$TAB" -k10,10nr -k6,6nr -k1,1n | cut -f2-12,14
}

q_next_id() { echo "j$(( $(awk -F'\t' '$2 == "add" || $2 == "done" { i = $3; sub(/^j/, "", i); if (i ~ /^[0-9]+$/ && i + 0 > m) m = i + 0 } END { print m + 0 }' "$J" 2>/dev/null) + 1 ))"; }

q_state() {  # q_state <id>: pending | held | done | cancelled; nothing for an id the queue never had
  [ -f "$J" ] || return 0
  awk -F'\t' -v id="$1" '$3 == id && $2 != "import" {
      if ($2 == "add") seen = 1; else if ($2 == "done") st = "done"; else if ($2 == "cancel") { if (st == "") st = "cancelled" }
      else if ($2 == "hold") held = 1; else if ($2 == "release") held = 0 }
    END { if (seen) print (st != "" ? st : (held ? "held" : "pending")) }' "$J"
}

cmd_add() {
  local dir=$top prio=normal mem=- pn sha ah id
  while :; do case ${1:-} in
    --dir) dir=${2:?add: --dir wants a checkout}; shift 2 ;;
    --prio) prio=${2:?add: --prio wants gate|urgent|normal|filler}; shift 2 ;;
    --mem) mem=${2:?add: --mem wants GB}; shift 2 ;;
    *) break ;;
  esac; done
  [ $# -eq 6 ] || { echo "usage: cloud-batch.sh add [--dir <checkout>] [--prio gate|urgent|normal|filler] [--mem GB] <owner> <ref> <n> <est_min> <paths,comma> '<cmd>'" >&2; exit 2; }
  local owner=$1 ref=$2 n=$3 est=$4 paths=$5 cmd=$6
  case "$n$est" in ''|*[!0-9]*) echo "add: n and est_min are whole numbers" >&2; exit 2 ;; esac
  case "$mem" in -|[0-9]|[0-9][0-9]|[0-9].[0-9]) ;; *) echo "add: --mem is GB (a number)" >&2; exit 2 ;; esac
  pn=$(prio_num "$prio") || { echo "add: --prio is gate, urgent, normal or filler" >&2; exit 2; }
  case "$*$dir" in *"$TAB"*|*$'\n'*) echo "add: no tabs or newlines in fields" >&2; exit 2 ;; esac
  dir=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || { echo "add: --dir is not a git checkout" >&2; exit 2; }
  read -r sha ah < <(spec_make "$dir" "$ref") || exit 2  # pinned now: the commit, and the build products as a set in S3
  [ -n "$paths" ] || paths=-  # read with a tab IFS would swallow an empty field
  q_import_legacy
  q_lock
  id=$(q_next_id)
  j_emit add "$id" "$owner" "$sha" "$n" "$est" "$paths" "$cmd" "$dir" "$pn" "$mem" "$ah"
  q_unlock
  echo "queued $id ($owner, ${sha:0:9}, n=$n, ~${est} min, $(prio_name "$pn"), products ${ah}, $dir)"
}

q_event() {  # q_event cancel|hold|release <id…>: the state is looked at inside the lock (a done that lands first wins; a cancel after it is a no-op)
  local op=$1 id st; shift
  [ $# -gt 0 ] || { echo "usage: cloud-batch.sh $op <id…>" >&2; exit 2; }
  q_import_legacy
  for id in "$@"; do
    q_lock; st=$(q_state "$id")
    case $st in
      pending|held) j_emit "$op" "$id"; q_unlock; echo "$op $id" ;;
      done|cancelled) q_unlock; echo "$op $id: already $st, nothing to do" ;;
      *) q_unlock; echo "$op: $id was never in this queue" >&2; exit 2 ;;
    esac
  done
}

cmd_prio() {
  local pn st
  [ $# -eq 2 ] || { echo "usage: cloud-batch.sh prio <id> gate|urgent|normal|filler" >&2; exit 2; }
  pn=$(prio_num "$2") || { echo "prio: gate, urgent, normal or filler" >&2; exit 2; }
  q_import_legacy
  q_lock; st=$(q_state "$1")
  case $st in
    pending|held) j_emit prio "$1" "$pn"; q_unlock; echo "prio $1 $(prio_name "$pn")" ;;
    done|cancelled) q_unlock; echo "prio $1: already $st, nothing to do" ;;
    *) q_unlock; echo "prio: $1 was never in this queue" >&2; exit 2 ;;
  esac
}

cmd_edit() {  # cancel + add with a new id: the old row stays in the journal, the new spec is what runs
  local old=${1:-} row n est paths cmd prio mem owner sha dir ah newref= pn id st
  shift || :
  [ -n "$old" ] || { echo "usage: cloud-batch.sh edit <id> [--n N] [--est M] [--cmd C] [--paths P] [--prio X] [--mem GB] [--ref R | --pin]" >&2; exit 2; }
  q_import_legacy
  row=$(q_replay all | awk -F'\t' -v id="$old" '$2 == id') ; [ -n "$row" ] || { echo "edit: $old is not a job that can still change (done, cancelled or unknown)" >&2; exit 2; }
  IFS=$TAB read -r _ _ owner sha n est paths cmd dir prio mem ah _ <<< "$row"
  prio=$(prio_name "$prio")
  while [ $# -gt 0 ]; do case $1 in
    --n) n=${2:?}; shift 2 ;; --est) est=${2:?}; shift 2 ;; --cmd) cmd=${2:?}; shift 2 ;; --paths) paths=${2:?}; shift 2 ;;
    --prio) prio=${2:?}; shift 2 ;; --mem) mem=${2:?}; shift 2 ;; --ref) newref=${2:?}; shift 2 ;;
    --pin) newref=$sha; shift ;;  # the same commit, products snapshotted again from the checkout as it is now (a job whose set is gone, or never had one)
    *) echo "edit: unknown option $1" >&2; exit 2 ;;
  esac; done
  [ -z "$newref" ] || { read -r sha ah < <(spec_make "$dir" "$newref") || exit 2; }
  pn=$(prio_num "$prio") || { echo "edit: bad priority" >&2; exit 2; }
  case "$n$est" in ''|*[!0-9]*) echo "edit: n and est are whole numbers" >&2; exit 2 ;; esac
  q_lock
  st=$(q_state "$old")
  case $st in pending|held) ;; *) q_unlock; echo "edit: $old is $st now; nothing changed" >&2; exit 2 ;; esac  # (it ended while the spec was made)
  j_emit cancel "$old"
  id=$(q_next_id)
  j_emit add "$id" "$owner" "$sha" "$n" "$est" "$paths" "$cmd" "$dir" "$pn" "$mem" "$ah"
  q_unlock
  echo "edit $old -> $id"
}

cmd_retry() {  # retry <id>…: a job that ended failed or stalled runs again as it was specified (same commit, same product set, its last priority) under a new id.
  # edit cannot (a done job is no longer a spec that can change); a job that ended 0 is never rerun, nor one whose spec is already pending (a second retry)
  local old row end id dup bad=0
  [ $# -gt 0 ] || { echo "usage: cloud-batch.sh retry <id>…" >&2; exit 2; }
  q_import_legacy
  for old in "$@"; do
    q_lock
    row=$(awk -F'\t' -v id="$old" '$2 == "prio" && $3 == id { p = $4 } $2 == "add" && $3 == id { r = $0 }
      END { if (r != "") { n = split(r, f, "\t"); if (p != "") f[11] = p; for (k = 4; k <= n; k++) printf "%s%s", f[k], (k < n ? "\t" : "\n") } }' "$J")
    end=$(awk -F'\t' -v id="$old" '$2 == "done" && $3 == id { s = $6 } END { print s }' "$J")
    case $(q_state "$old"):$end in
      done:failed|done:stalled) ;;
      *) q_unlock; echo "retry: $old is not a job that ended failed or stalled ($(q_state "$old")${end:+ $end}); nothing queued" >&2; bad=1; continue ;;
    esac
    dup=$(IFS=$TAB; set -- $row; q_replay all | awk -F'\t' -v s="$2" -v c="$6" -v d="$7" '$4 == s && $8 == c && $9 == d { print $2; exit }')
    if [ -n "$dup" ]; then q_unlock; echo "retry: $old is already queued again as $dup; nothing queued" >&2; bad=1; continue; fi
    id=$(q_next_id)
    j_emit add "$id" "$row"
    q_unlock
    echo "retry $old -> $id"
  done
  [ $bad -eq 0 ] || exit 2  # (the others are queued)
}
