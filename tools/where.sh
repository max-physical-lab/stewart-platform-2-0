#!/bin/sh
# sh tools/where.sh: where a heavy job fits right now (user, 2026-10-23: oscar and felix are both full,
# memory-gated lanes; the caller picks). For each machine: lane slots free/total (tools/lane.sh's lock
# files), available GB (tools/plat.sh plat_availgb: what the lane's memory gate reads), load average
# and cores, the lane jobs running (one the memory watchdog stopped: PAUSED, with its reason) and waiting, and the other heavy processes (RSS ≥ 0.2 GB, python or
# node, outside the lane: an RL run, a session's pytest). The other machine is asked over ssh with a
# 4 s timeout, once; unreachable, it says so (oscar sleeps, that is normal). This script and plat.sh go
# over ssh on stdin: the other machine needs no checkout of this version.
#   oscar:  sh tools/where.sh            felix:  sh tools/felix-run.sh [-m GB] <n> <ref> '<cmd>' [path …]
set -u
dir=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}
here=$(dirname "$0")
command -v plat_ncpu >/dev/null 2>&1 || . "$here/plat.sh"
command -v lane_slot_free >/dev/null 2>&1 || . "$here/lane-lib.sh"

probe() {  # this machine's facts, as lines the report below prints
  n=$(plat_laneslots) free=0 i=0
  while [ $i -lt "$n" ]; do
    lane_slot_free "$dir/$i.lock" && free=$((free + 1))
    i=$((i + 1))
  done
  echo "lane $free $n $(plat_availgb) $(plat_loadavg) $(plat_ncpu) ${SP2_LANE_FLOOR_GB:-2} $(plat_swapping)"
  # a running job: the outermost lockf of its chain (one lockf a slot, each around the next); its command after ` lane `
  # The lock word is lockf(1) on a Mac and tools/lockf.sh (run by sh: flock on Linux, which has no lockf) elsewhere: both match.
  # PAUSED: the memory watchdog (tools/lane-mem.sh) stopped it; $dir/paused/<its lane.sh pid> = "<epoch> <kb> <reason>", an ancestor of the lockf
  pz=$(for f in "$dir"/paused/*; do [ -e "$f" ] && echo "${f##*/} $(head -n 1 "$f" | cut -d ' ' -f 3-)"; done 2>/dev/null)
  ps -axwwo pid=,ppid=,etime=,command= | pz="$pz" awk -v d="$dir/" '  # (pz: several lines, so by ENVIRON: BSD awk -v refuses a newline)
    { pid[$1] = $2; cmd[$1] = $0 }
    END { for (p in cmd) {
      line = cmd[p]; if (index(line, "-k -s -t 1 " d) == 0 || line !~ /^ *[0-9]+ +[0-9]+ +[^ ]+ +(sh +[^ ]*lockf\.sh|lockf) -k -s -t 1 /) continue
      if (cmd[pid[p]] ~ /lockf(\.sh)? -k -s -t 1 /) continue  # inside another job-slot lockf: not the outermost
      k = gsub(/lockf(\.sh)? -k -s -t 1 /, "&", line); split(cmd[p], f, " ")
      tail = cmd[p]; sub(/.* lane /, "", tail)
      printf "job %s %d %s %s\n", p, k, f[3], substr(tail, 1, 90)
      n = split(ENVIRON["pz"], rows, "\n"); a = pid[p]
      for (i = 0; a > 1 && i < 4; i++) {
        for (r = 1; r <= n; r++) { split(rows[r], w, " "); if (w[1] == a) { printf "paused %s %s\n", p, substr(rows[r], length(w[1]) + 2); i = 9 } }
        a = pid[a] } } }'
  for t in $(ls "$dir/queue" 2>/dev/null); do  # <key>-<pid>-<slots>
    q=${t#*-}
    ! kill -0 "${q%-*}" 2>/dev/null || echo "wait ${q%-*} ${t##*-}"
  done
  # other heavy python/node: not a lane job's (its environment has SP2_LANE_GRANT=1)
  if [ "$(plat_os)" = darwin ]; then ps -axwwEo pid=,rss=,command=; else ps -axwwo pid=,rss=,command=; fi | awk '
    $2 >= 204800 && $3 ~ /(python|node|uv)/ && $0 !~ /SP2_LANE_GRANT=1/ {
      line = $0; sub(/^ *[0-9]+ +[0-9]+ +/, "", line); printf "heavy %s %.1f %s\n", $1, $2 / 1048576, substr(line, 1, 90) }' | sort -k3 -rn | head -n 8
}

report() {  # report <name> <this machine?> : the probe's lines (here, or over ssh) as a block
  name=$1; out=$2
  [ -n "$out" ] || { echo "$name: unreachable (ssh timed out; not retried)"; return; }
  echo "$out" | awk -v name="$name" '
    $1 == "lane" { printf "%s  lane %d/%d slots free (%.1f GB)   available %.1f GB (floor %s)%s   load %s on %d cores\n", name, $2, $3, $2 / 2, $4, $7, ($8 == 1) ? "   PAGING" : "", $5, $6; next }
    $1 == "job"  { printf "    running pid %s  %d slots  %s  %s\n", $2, $3, $4, substr($0, index($0, $5)); next }
    $1 == "paused" { printf "      PAUSED (SIGSTOP, the memory watchdog): %s\n", substr($0, index($0, $3)); next }
    $1 == "wait" { w++; ws += $3; next }
    $1 == "heavy" { printf "    other   pid %s  %s GB  %s\n", $2, $3, substr($0, index($0, $4)); next }
    END { if (w) printf "    waiting %d job(s), %d slots\n", w, ws }'
}

if [ "${1:-}" = --probe ]; then probe; exit 0; fi  # (the other machine runs only this: it has no checkout, so the table is read below)

tool=where
. "$here/felix-lib.sh"  # the host table ($oscar, $felix) and ssh_ (tools/felix-lib.sh: jq and deploy/endpoints.json, or it says so and exits 2)

me=$(plat_machine); [ "$me" != unknown ] || me=  # (tools/plat.sh: by the Tailscale IP)
lane_files=$(sed -e 's/#.*//' -e '/^ *$/d' -e 's|^|tools/|' "$here/lane-files")  # the lane files a probe on the other Mac needs (tools/lane-files)
for r in oscar felix; do
  if [ "$r" = "$me" ] || { [ -z "$me" ] && [ "$r" = oscar ]; }; then  # no Tailscale IP of either: this machine reports as oscar
    report "$r (here)" "$(probe)"
  else
    host=$oscar; [ "$r" = oscar ] || host=$felix
    report "$r" "$(COPYFILE_DISABLE=1 tar --no-xattrs -C "$here/.." -cf - tools/where.sh $lane_files 2>/dev/null | ssh_timeout=4 ssh_ "$host" 'd=$(mktemp -d /tmp/sp2-where.XXXXXX) && tar -C "$d" -xf - && sh "$d/tools/where.sh" --probe; r=$?; rm -rf "$d"; exit $r' 2>/dev/null)"
  fi
done
# this checkout's web/assets: what felix-run would ship from here (host/tools/assetspair.py: the leaf judge and the pair: fresh or stale, and why)
if [ -f "$here/../host/assetspair.py" ] && command -v uv >/dev/null 2>&1; then
  assets=$(cd "$here/.." && uv run python -m host.tools.assetspair 2>&1) || :
  echo "assets here: ${assets:-unknown: no output from host/tools/assetspair.py}"
fi
