#!/bin/sh
# lockf(1) with its arguments and exit status, on every platform: sh tools/lockf.sh [-k] [-s] [-n] [-w] [-t seconds] file command [arguments...]
# This is hw-console's hwc/ops/sh/lockf.sh (the Linux branch is flock(1); on a Mac it execs lockf itself); this file only finds it.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/lockf.sh" "$@"
