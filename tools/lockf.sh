#!/bin/sh
# lockf(1) with its arguments and exit status, on every platform: sh tools/lockf.sh [-k] [-s] [-n] [-t seconds] [-w] file command [arguments…]
# Darwin: exec lockf(1), so the process is lockf with the argument list the caller wrote (where.sh and lanewatch match those command lines).
# Linux has no lockf(1): flock(1) takes the same lock, the same way.
#   -k  keep the lock file (else it is removed while the lock is still held, after the command: lockf's order)
#   -s  quiet: a busy lock is only the exit status (lockf's other messages still print)
#   -t  0 fails at once; N waits at most N seconds; no -t waits for ever
#   -n  the lock file must exist (69 when not); -w is accepted and ignored, as lockf's is on a read-only open
#   exit: the command's status; 75 when the lock is held (EX_TEMPFAIL); 73 when the lock file cannot be opened
# The one lock primitive: callers never spell flock or lockf themselves. SP2_PLAT_OS=linux forces the Linux branch (tests).
case ${SP2_PLAT_OS:-$(uname -s)} in
  Darwin|darwin) exec lockf "$@" ;;
esac
k= s= n= t=
while [ $# -gt 0 ]; do
  case $1 in
    -t) t=$2; shift 2 ;;
    -[ksnw]*)
      o=${1#-}; shift
      while [ -n "$o" ]; do
        case $o in k*) k=1 ;; s*) s=1 ;; n*) n=1 ;; esac
        o=${o#?}
      done ;;
    *) break ;;
  esac
done
[ $# -ge 2 ] || { echo "usage: lockf [-k] [-s] [-n] [-t seconds] file command [arguments…]" >&2; exit 64; }
file=$1; shift
[ -z "$n" ] || [ -e "$file" ] || exit 69
: >>"$file" 2>/dev/null || { echo "lockf: $file: cannot open the lock file" >&2; exit 73; }
case $t in
  '') w= ;;
  0) w=-n ;;
  *) w="-w $t" ;;
esac
# flock(1) exits 75 when it cannot take the lock (-E); the command's own status comes back otherwise. Without -k the command runs
# under sh, which removes the file before flock releases the lock (a waiter on the old inode cannot then lock a second copy).
if [ -n "$k" ]; then
  flock -E 75 $w "$file" "$@"
else
  flock -E 75 $w "$file" sh -c 'rc=0; "$@" || rc=$?; rm -f "$0"; exit $rc' "$file" "$@"
fi
r=$?
[ "$r" -ne 75 ] || [ -n "$s" ] || echo "lockf: $file: already locked" >&2
exit $r
