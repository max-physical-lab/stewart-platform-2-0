#!/bin/sh
# sh tools/rtf.sh [command …]: an RTF / wall-time measurement on THIS machine (oscar), alone.
#   - never the cloud box (SP2_LOCAL=1: another CPU would make the number meaningless);
#   - one at a time (lockf /tmp/sp2-rtf.lock, the lock the live twin's measurements already use);
#   - refuses on a busy machine: the 1-minute load average above half the performance cores
#     (SP2_RTF_FORCE=1 measures anyway; the number then says "loaded").
# No command: the tests marked `timing` (pytest -m timing), the only tests the box does not run.
set -u
. "$(dirname "$0")/plat.sh"
[ $# -gt 0 ] || set -- uv run pytest -q -n0 -m timing tests/
load=$(plat_loadavg) pc=$(plat_pcores)
if awk -v l="$load" -v p="$pc" 'BEGIN { exit !(l > p / 2) }' && [ -z "${SP2_RTF_FORCE:-}" ]; then
  echo "rtf: load $load on $pc performance cores: not quiet enough to measure (SP2_RTF_FORCE=1 overrides)" >&2
  exit 75
fi
echo "rtf: $(plat_os), load $load, $pc performance cores" >&2
SP2_LOCAL=1 exec lockf -k /tmp/sp2-rtf.lock "$@"
