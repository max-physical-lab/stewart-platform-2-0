#!/bin/sh
# Source me (`. tools/plat.sh`, from a POSIX sh or bash): the machine facts the tools need, the same on
# Darwin and Linux, so no script calls sysctl or stat -f by hand (their flags mean different things on each:
# on Linux `stat -f` is the filesystem, `stat -c` the file).
#   plat_os              darwin | linux
#   plat_ncpu            logical CPUs
#   plat_pcores          performance cores (Apple Silicon: hw.perflevel0; elsewhere: all CPUs)
#   plat_pcores_physical the same, physical cores (Linux: distinct package/core pairs of /sys topology, else nproc --all); what rtf.sh's quiet threshold counts
#   plat_membytes        physical RAM, bytes
#   plat_memgb           physical RAM, whole GB (rounded down)
#   plat_availgb         memory available to a new process, GB (macOS: free + inactive + speculative + purgeable pages of vm_stat; Linux: MemAvailable); SP2_PLAT_AVAIL_GB=<GB> or SP2_PLAT_AVAIL_FILE=<file, read at each call> overrides it (tests)
#   plat_swapping        1 when the machine is paging now, else 0 (macOS: kernel pressure level 4 = critical, or ≥ SP2_SWAP_PAGES, default 256, swapouts in 1 s;
#                        not level 2 = warn: it holds for hours on a full compressor with 0 swapouts — 10-23 it blocked a 1 GB job 35 min;
#                        Linux: PSI memory some avg10 ≥ 10, else pswpout in 1 s); plat_availgb misses it (2026-10-23: 3 GB "available"
#                        while oscar thrashed, 3.9 GB swap, load 90, CPU 38 % idle); SP2_PLAT_SWAPPING=0|1 or SP2_PLAT_SWAPPING_FILE overrides it (tests)
#   plat_swapused        MB of swap in use (macOS vm.swapusage, Linux SwapTotal − SwapFree); SP2_PLAT_SWAPUSED_MB or SP2_PLAT_SWAPUSED_FILE overrides it (tests)
#   plat_now             epoch seconds with milliseconds (macOS date has no %N)
#   plat_pstart <pid>    the process's start time as one word (empty: gone, or a zombie): with the pid it names one process, a recycled pid does not match
#   plat_tree <pid>      the descendants of <pid> (not itself), parents before children: "pid rss_kb" lines (ps -axo, the same flags on both)
#   plat_tree_rss <pid>  KB resident of <pid> and its descendants, summed (a shared page counts in each process: over, never under);
#                        SP2_PLAT_RSS_FILE ("<pid> <kb>" lines, read at each call) overrides a pid it names (tests). What tools/lane-mem.sh charges a running job.
#   plat_footprint       "<pid> <phys_footprint KB>" of every process, macOS only (top's MEM: resident + compressed + swapped dirty pages, which ps rss
#                        leaves out; Linux prints nothing); SP2_PLAT_FOOT_FILE ("<pid> <kb>" lines, read at each call) replaces it (tests)
#   plat_machine         oscar | felix | unknown, by this Mac's Tailscale IP (SP2_PLAT_MACHINE overrides: tests)
#   plat_procsnap        "pid ppid rss_kb start" of every live, non-zombie process from ONE ps (start spelled as plat_pstart): a scan reads many pids' starts and trees without a ps each
#   plat_laneslots       tools/lane.sh's half-GB slots here: 2·(RAM GB − SP2_LANE_RESERVE, default 4), at least 2
#   plat_loadavg         the 1-minute load average
#   plat_mtime <file>    modification time, epoch seconds (0: missing)
#   plat_size <file>     size in bytes (0: missing)
#   plat_sha256 [file …] sha256sum or shasum -a 256 (whichever exists): "<sha256>  <file>" lines
#   plat_clone [cp flags] <src> <dst>  recursive copy as APFS clones (macOS cp -c) or reflinks (GNU cp --reflink=auto): the same bytes, no extra
#                        disk where the filesystem can; flags such as -H go before the paths
#   plat_boottime        the machine's boot time, epoch seconds (macOS kern.boottime; Linux /proc/stat btime); empty when unknown
# SP2_PLAT_OS=darwin|linux forces the branch. `nproc --all`: plain nproc obeys OMP_NUM_THREADS (=1 in the
# test env) and reported a 1-CPU box.
case ${SP2_PLAT_OS:-$(uname -s)} in
  Darwin|darwin) _plat=darwin ;;
  *) _plat=linux ;;
esac
# The stat flavour is probed from the tool that is here, not taken from the OS branch: SP2_PLAT_OS=darwin on a GNU host (tests) must still read
# mtimes (BSD `stat -f` on GNU prints the filesystem, not the file). GNU stat takes -c; BSD stat rejects it.
if stat -c %Y / >/dev/null 2>&1; then _stat_gnu=1; else _stat_gnu=; fi
plat_os() { echo "$_plat"; }
plat_ncpu() {
  if [ "$_plat" = darwin ]; then sysctl -n hw.ncpu; else nproc --all; fi
}
plat_pcores() {
  if [ "$_plat" = darwin ]; then sysctl -n hw.perflevel0.logicalcpu 2>/dev/null || sysctl -n hw.ncpu; else nproc --all; fi
}
plat_pcores_physical() {
  if [ "$_plat" = darwin ]; then sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || sysctl -n hw.physicalcpu; return; fi
  # Linux: the distinct (package, core) pairs of the CPU topology; nproc --all when /sys has none (a container, a VM)
  if [ -r /sys/devices/system/cpu/cpu0/topology/core_id ]; then
    for t in /sys/devices/system/cpu/cpu[0-9]*/topology; do echo "$(cat "$t/physical_package_id")-$(cat "$t/core_id")"; done | sort -u | wc -l | tr -d ' '
  else nproc --all; fi
}
plat_membytes() {
  if [ "$_plat" = darwin ]; then sysctl -n hw.memsize; else awk '/^MemTotal:/ { print $2 * 1024 }' /proc/meminfo; fi
}
plat_memgb() { echo $(($(plat_membytes) / 1073741824)); }
plat_availgb() {  # memory a new process can have without pushing the machine into swap, GB (one decimal)
  if [ -n "${SP2_PLAT_AVAIL_FILE:-}" ] && [ -r "$SP2_PLAT_AVAIL_FILE" ]; then cat "$SP2_PLAT_AVAIL_FILE"; return; fi  # tests: a file read at each call
  if [ -n "${SP2_PLAT_AVAIL_GB:-}" ]; then echo "$SP2_PLAT_AVAIL_GB"; return; fi
  if [ "$_plat" = darwin ]; then  # free + inactive + speculative + purgeable pages (the cache the kernel gives back)
    vm_stat | awk '/page size of/ { ps = $8 } /^Pages (free|inactive|speculative|purgeable):/ { gsub(/\./, "", $NF); n += $NF }
      END { printf "%.1f\n", n * ps / 1073741824 }'
  else awk '/^MemAvailable:/ { printf "%.1f\n", $2 / 1048576 }' /proc/meminfo; fi
}
plat_swapping() {  # paging now (see the header): a gate on "available" alone admits work into a thrashing machine
  if [ -n "${SP2_PLAT_SWAPPING_FILE:-}" ] && [ -r "$SP2_PLAT_SWAPPING_FILE" ]; then cat "$SP2_PLAT_SWAPPING_FILE"; return; fi  # tests: read at each call
  if [ -n "${SP2_PLAT_SWAPPING:-}" ]; then echo "$SP2_PLAT_SWAPPING"; return; fi
  _t=${SP2_SWAP_PAGES:-256}
  if [ "$_plat" = darwin ]; then
    [ "$(sysctl -n kern.memorystatus_vm_pressure_level 2>/dev/null || echo 1)" -lt 4 ] || { echo 1; return; }
    _a=$(vm_stat | awk '/^Swapouts:/ { gsub(/\./, "", $NF); print $NF }'); sleep 1
    _b=$(vm_stat | awk '/^Swapouts:/ { gsub(/\./, "", $NF); print $NF }')
  elif [ -r /proc/pressure/memory ]; then
    awk '/^some/ { split($2, a, "="); exit !(a[2] + 0 >= 10) }' /proc/pressure/memory && echo 1 || echo 0; return
  else
    _a=$(awk '/^pswpout/ { print $2 }' /proc/vmstat); sleep 1; _b=$(awk '/^pswpout/ { print $2 }' /proc/vmstat)
  fi
  [ $((${_b:-0} - ${_a:-0})) -ge "$_t" ] && echo 1 || echo 0
}
plat_swapused() {  # MB of swap in use: the watchdog (tools/lane-mem.sh) reads its growth, not the level
  if [ -n "${SP2_PLAT_SWAPUSED_FILE:-}" ] && [ -r "$SP2_PLAT_SWAPUSED_FILE" ]; then cat "$SP2_PLAT_SWAPUSED_FILE"; return; fi
  if [ -n "${SP2_PLAT_SWAPUSED_MB:-}" ]; then echo "$SP2_PLAT_SWAPUSED_MB"; return; fi
  if [ "$_plat" = darwin ]; then  # total = 2048.00M  used = 1130.25M  free = 917.75M  (encrypted)
    sysctl -n vm.swapusage | awk '{ for (i = 1; i < NF; i++) if ($i == "used") { v = $(i + 2) + 0; if ($(i + 2) ~ /G$/) v *= 1024; printf "%.0f\n", v; exit } }'
  else awk '/^SwapTotal:/ { t = $2 } /^SwapFree:/ { f = $2 } END { printf "%.0f\n", (t - f) / 1024 }' /proc/meminfo; fi
}
plat_now() { perl -MTime::HiRes=time -e 'printf "%.3f\n", time'; }
plat_pstart() {  # a zombie (killed, its parent has not waited) is gone: it holds no memory and no children
  ps -o stat=,lstart= -p "$1" 2>/dev/null | awk '$1 !~ /^Z/ { $1 = ""; gsub(/ +/, "_"); print }'
}
plat_procsnap() {
  ps -axo pid=,ppid=,rss=,stat=,lstart= | awk '$4 !~ /^Z/ { s = ""; for (i = 5; i <= NF; i++) s = s "_" $i; print $1, $2, $3, s }'
}
plat_tree() {  # breadth first from <pid>: a parent before its children (a stop or a continue goes down the tree)
  ps -axo pid=,ppid=,rss= | awk -v root="$1" '
    { kid[$2] = kid[$2] " " $1; rss[$1] = $3 }
    END { q[0] = root; h = 0; t = 1
      seen[root] = 1  # a pid-reuse cycle in a non-atomic /proc scan must not loop
      while (h < t) { n = split(kid[q[h++]], c, " "); for (i = 1; i <= n; i++) if (!(c[i] in seen)) { seen[c[i]] = 1; q[t++] = c[i]; print c[i], rss[c[i]] } } }'
}
plat_machine() {
  if [ -n "${SP2_PLAT_MACHINE:-}" ]; then echo "$SP2_PLAT_MACHINE"; return; fi
  ifconfig 2>/dev/null | awk '/inet 100\.79\.106\.79 / { m = "oscar" } /inet 100\.118\.39\.104 / { m = "felix" } END { print m ? m : "unknown" }'
}
plat_footprint() {  # one top call is ~0.4 s for every process (623 MB against footprint(1)'s 624): tools/lane-mem.sh caches it
  if [ -n "${SP2_PLAT_FOOT_FILE:-}" ]; then [ ! -r "$SP2_PLAT_FOOT_FILE" ] || cat "$SP2_PLAT_FOOT_FILE"; return 0; fi
  [ "$_plat" = darwin ] || return 0
  top -l 1 -n 100000 -stats pid,mem 2>/dev/null | awk '$1 ~ /^[0-9]+$/ && $2 ~ /^[0-9.]+[BKMGT]?[+-]?$/ {
    v = $2; sub(/[+-]$/, "", v); u = substr(v, length(v)); k = 1 / 1024
    if (u == "K") k = 1; else if (u == "M") k = 1024; else if (u == "G") k = 1048576; else if (u == "T") k = 1073741824
    if (u ~ /[BKMGT]/) sub(/.$/, "", v)
    printf "%s %d\n", $1, v * k }'
}
plat_tree_rss() {
  if [ -n "${SP2_PLAT_RSS_FILE:-}" ] && [ -r "$SP2_PLAT_RSS_FILE" ]; then
    _k=$(awk -v p="$1" '$1 == p { print $2; exit }' "$SP2_PLAT_RSS_FILE"); [ -z "$_k" ] || { echo "$_k"; return; }
  fi
  { ps -o rss= -p "$1" 2>/dev/null; plat_tree "$1" | awk '{ print $2 }'; } | awk '{ s += $1 } END { print s + 0 }'
}
plat_laneslots() {  # the lane's half-GB slots (tools/lane.sh): 2·(RAM − SP2_LANE_RESERVE GB, default 4), at least 2; on oscar (the laptop in use) at most SP2_OSCAR_SLOTS (4: one 2 GB process), heavy work lives on felix (tools/run.sh)
  local cap=
  [ -n "${SP2_OSCAR_UNCAPPED:-}" ] || [ "$(plat_machine)" != oscar ] || cap=${SP2_OSCAR_SLOTS:-4}
  awk -v m="$(plat_memgb)" -v r="${SP2_LANE_RESERVE:-4}" -v c="$cap" 'BEGIN { x = int(2 * (m - r)); if (x < 2) x = 2; if (c != "" && x > c) x = c; print x }'
}
plat_diskgb() {  # free GB (whole) on the volume holding <path> (default .): df -k's "Available" column, the same on Darwin and Linux
  df -k "${1:-.}" | awk 'NR == 2 { print int($4 / 1048576) }'
}
plat_loadavg() {
  if [ "$_plat" = darwin ]; then sysctl -n vm.loadavg | awk '{ print $2 }'; else awk '{ print $1 }' /proc/loadavg; fi
}
plat_mtime() {
  [ -e "$1" ] || { echo 0; return; }
  if [ -n "$_stat_gnu" ]; then stat -c %Y "$1"; else stat -f %m "$1"; fi
}
plat_size() {
  [ -e "$1" ] || { echo 0; return; }
  if [ -n "$_stat_gnu" ]; then stat -c %s "$1"; else stat -f %z "$1"; fi
}
plat_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$@"; else shasum -a 256 "$@"; fi
}
plat_clone() {  # macOS: cp -cR (APFS clone); Linux: cp -R --reflink=auto (falls back to a copy); extra arguments are cp's own flags
  if [ "$_plat" = darwin ]; then cp -cR "$@"; else cp -R --reflink=auto "$@"; fi
}
plat_boottime() {  # the machine's boot time, epoch seconds (whole): a record of a job says which boot it ran in (tools/jobrec.py); empty when unknown
  if [ "$_plat" = darwin ]; then sysctl -n kern.boottime | sed -n 's/.*sec = \([0-9]*\).*/\1/p'; else awk '/^btime/ { print $2 }' /proc/stat; fi
}

# Opt-in switches are ON only for a value other than empty, 0, false, no or off. Every tool tests them with `[ -n "${SP2_<NAME>:-}" ]`,
# so SP2_LOCAL=0 would mean ON. Normalized once here, for every
# script that sources this file and for its children.
for _plat_f in SP2_LOCAL SP2_OSCAR_UNCAPPED SP2_NO_STAGES; do
  eval "_plat_v=\${$_plat_f:-}"
  case $_plat_v in 0|false|False|FALSE|no|No|NO|off|Off|OFF) unset "$_plat_f" ;; esac
done
unset _plat_f _plat_v
# plat_lockf_cmd <tools dir>: the lockf(1) command word for this platform, for a caller to run as $lockf_cmd -k -s -t 0 <file> <command…>.
# Darwin: lockf itself (so a process list reads the same as it always did). Linux has no lockf: the tools/lockf.sh shim, run by sh.
plat_lockf_cmd() {
  if [ "$_plat" = darwin ]; then echo lockf; else echo "sh $1/lockf.sh"; fi
}
