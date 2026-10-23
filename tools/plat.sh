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
#   plat_laneslots       tools/lane.sh's half-GB slots here: 2·(RAM GB − SP2_LANE_RESERVE, default 4), at least 2
#   plat_loadavg         the 1-minute load average
#   plat_mtime <file>    modification time, epoch seconds (0: missing)
#   plat_size <file>     size in bytes (0: missing)
#   plat_sha256 [file …] sha256sum or shasum -a 256 (whichever exists): "<sha256>  <file>" lines
# SP2_PLAT_OS=darwin|linux forces the branch. `nproc --all`: plain nproc obeys OMP_NUM_THREADS (=1 in the
# test env) and reported a 1-CPU box.
case ${SP2_PLAT_OS:-$(uname -s)} in
  Darwin|darwin) _plat=darwin ;;
  *) _plat=linux ;;
esac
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
plat_laneslots() {  # the lane's half-GB slots (tools/lane.sh): 2·(RAM − SP2_LANE_RESERVE GB, default 4), at least 2
  awk -v m="$(plat_memgb)" -v r="${SP2_LANE_RESERVE:-4}" 'BEGIN { x = int(2 * (m - r)); print (x < 2) ? 2 : x }'
}
plat_loadavg() {
  if [ "$_plat" = darwin ]; then sysctl -n vm.loadavg | awk '{ print $2 }'; else awk '{ print $1 }' /proc/loadavg; fi
}
plat_mtime() {
  [ -e "$1" ] || { echo 0; return; }
  if [ "$_plat" = darwin ]; then stat -f %m "$1"; else stat -c %Y "$1"; fi
}
plat_size() {
  [ -e "$1" ] || { echo 0; return; }
  if [ "$_plat" = darwin ]; then stat -f %z "$1"; else stat -c %s "$1"; fi
}
plat_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$@"; else shasum -a 256 "$@"; fi
}
