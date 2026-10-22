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
