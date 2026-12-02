#!/bin/sh
# lockf(1) with its arguments and exit status, on every platform: sh tools/lockf.sh [-k] [-s] [-n] [-w] [-t seconds] file command [arguments…]
# Darwin: exec lockf(1), so the process is lockf with the argument list the caller wrote (where.sh and lanewatch match those command lines).
# Linux has no lockf(1): flock(1) takes the same lock, the same way. Options cluster and take attached or separate values as getopt does
# (-kt 0, -k -t0, -t0 all work).
#   -k  keep the lock file (else it is removed while the lock is still held, after the command: lockf's order)
#   -s  quiet: a busy lock is only the exit status (lockf's other messages still print)
#   -t  0 fails at once; N waits at most N seconds; no -t waits for ever
#   -n  the lock file must exist (69 when not); -w is accepted and ignored, as lockf's is on a read-only open
#   exit: the command's status; 75 when the lock is held (EX_TEMPFAIL); 73 when the lock file cannot be opened
# Linux locking: the file is opened and flock'ed on fd 9, and the lock is kept only while the path still names that inode. A holder that
# removes the file (no -k) frees the old inode; a waiter that got that inode's lock sees the path gone or replaced and retries on the new
# one, so two holders never overlap (flock locks belong to an inode, so a waiter on a removed one would otherwise run beside a newcomer).
# The one lock primitive: callers never spell flock or lockf themselves. SP2_PLAT_OS=linux forces the Linux branch (tests).
case ${SP2_PLAT_OS:-$(uname -s)} in
  Darwin|darwin) exec lockf "$@" ;;
esac
usage() { echo "usage: lockf [-k] [-s] [-n] [-t seconds] file command [arguments…]" >&2; exit 64; }
k= s= n= t= tset=
while [ $# -gt 0 ]; do
  case $1 in
    --) shift; break ;;
    -?*)
      o=${1#-}; shift
      while [ -n "$o" ]; do
        c=${o%"${o#?}"}; o=${o#?}
        case $c in
          k) k=1 ;;
          s) s=1 ;;
          n) n=1 ;;
          w) ;;
          t)
            if [ -n "$o" ]; then t=$o; else [ $# -gt 0 ] || usage; t=$1; shift; fi
            o= tset=1 ;;
          *) usage ;;
        esac
      done ;;
    *) break ;;
  esac
done
if [ -n "$tset" ]; then case $t in ''|*[!0-9]*) usage ;; esac; fi
[ $# -ge 2 ] || usage
file=$1; shift
# lock_it: 0 locked (fd 9 held), 75 busy, 69 no such file (-n), 73 cannot open, else flock's own status. It retries when the path
# no longer names the inode it locked; the -t budget is the whole wait, across retries.
end=
if [ -n "$tset" ] && [ "$t" -gt 0 ]; then end=$(( $(date +%s) + t )); fi
lock_it() {
  while :; do
    [ -z "$n" ] || [ -e "$file" ] || return 69
    ( : >>"$file" ) 2>/dev/null || return 73  # (a subshell: a failing exec redirection would end this shell)
    exec 9>>"$file"
    w=
    if [ -n "$tset" ]; then
      if [ "$t" -eq 0 ]; then w=-n
      else
        left=$(( end - $(date +%s) ))
        [ "$left" -gt 0 ] || return 75
        w="-w $left"
      fi
    fi
    flock -E 75 $w 9 || return $?
    # (the inode numbers, not test -ef: on Darwin, stat of /dev/fd/9 reports devfs's device, not the file's)
    fd_ino=$(ls -iL /dev/fd/9 2>/dev/null | awk '{ print $1 }')
    path_ino=$(ls -iL "$file" 2>/dev/null | awk '{ print $1 }')
    [ -n "$fd_ino" ] && [ "$fd_ino" = "$path_ino" ] && return 0
    exec 9>&-
  done
}
lock_it; rc=$?
case $rc in
  0) ;;
  75) [ -n "$s" ] || echo "lockf: $file: already locked" >&2; exit 75 ;;
  69) exit 69 ;;
  73) echo "lockf: $file: cannot open the lock file" >&2; exit 73 ;;
  *) exit "$rc" ;;
esac
"$@"; r=$?
[ -n "$k" ] || rm -f "$file"  # still under the lock: a waiter that gets this inode sees the path gone and retries
exit $r
