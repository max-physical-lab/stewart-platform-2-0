#!/bin/sh
# Source me (`. tools/plat.sh`, from a POSIX sh or bash): the machine facts the tools need, the same on Darwin and Linux (plat_os, plat_ncpu,
# plat_availgb, plat_machine, plat_laneslots, plat_clone ...): hw-console's hwc/ops/sh/plat.sh, which has the list and the SP2_PLAT_* test
# overrides (HWC_PLAT_*, or this project's prefix: deploy/ops.json `env_prefix`). This file is the one place that finds hwc's shell tools
# (hwc/ops/sh, shipped in the hwc wheel) and the one that keeps the knob this project named before the move: SP2_SWAP_PAGES (hwc: PLAT_SWAP_PAGES). The other scripts (tools/lockf.sh, deploy/*.sh) source it.
#
# sp2_hwc_ops [<root>...] sets and exports HWC_OPS_SH (hwc's shell tools), HWC_ENV_PREFIX (SP2: the one prefix of every SP2_* knob, with or
# without a table) and HWC_OPS_FILE (this checkout's deploy/ops.json, when it reads and jq is there). The first that answers, so a lane copy, a
# service's deploy directory and the other Mac's shipped probe all find them without a checkout of their own:
#   1 $HWC_OPS_SH (a caller's choice: tests, a hand run)   2 <root>/.hwc-ops (beside copied tools)
#   3 $UV_PROJECT_ENVIRONMENT (the keyed venv a felix-run job has)   4 <root>/.venv   5 the main checkout's .venv (same path on both Macs)
#   6 `uv run --frozen --no-sync hwc path ops` in <root>
# 5 and 6 are for a development checkout only: when a <root> is a release (~/deploy/sp2-<sha12>, resolved through the ~/deploy/<svc> link) the tools
# are the ones that release was prepared with (1-4), so a release with none gets no other checkout's version (#1091: deploying a sha decides which
# hwc the backup and the launchers run). <root>: each argument, then $HWC_ROOT, $here/.., the directory above the running script's and $PWD.
# Nothing found: status 78 and the remedy (a tool that guessed would act without the table).
_sp2_hwc_site() {  # _sp2_hwc_site <venv>: its site-packages hwc/ops/sh, if it has one
  for _s in "$1"/lib/python*/site-packages/hwc/ops/sh; do
    [ -r "$_s/ops-lib.sh" ] && { HWC_OPS_SH=$_s; return 0; }
  done
  return 1
}
sp2_hwc_ops() {
  HWC_ENV_PREFIX=${HWC_ENV_PREFIX:-SP2}
  export HWC_ENV_PREFIX
  _roots=
  _release=
  for _r in "$@" "${HWC_ROOT:-}" "${here:+$here/..}" "$(dirname "$0")/.." "$PWD"; do
    [ -n "$_r" ] && [ -d "$_r" ] && _roots="$_roots
$(cd "$_r" && pwd)"
    case "$(cd "$_r" 2>/dev/null && pwd -P)" in */deploy/sp2-*) _release=1 ;; esac
  done
  if [ -z "${HWC_OPS_SH:-}" ] || [ ! -r "$HWC_OPS_SH/ops-lib.sh" ]; then
    HWC_OPS_SH=
    for _r in $(printf '%s\n' "$_roots" | awk 'NF && !seen[$0]++'); do
      if [ -r "$_r/.hwc-ops/ops-lib.sh" ]; then HWC_OPS_SH=$_r/.hwc-ops; break; fi
      if [ -n "${UV_PROJECT_ENVIRONMENT:-}" ] && _sp2_hwc_site "$UV_PROJECT_ENVIRONMENT"; then break; fi
      if _sp2_hwc_site "$_r/.venv"; then break; fi
    done
    [ -n "$HWC_OPS_SH" ] || [ -n "$_release" ] || _sp2_hwc_site "$HOME/project/max-physical-lab/stewart-platform-2-0/.venv" || true
    if [ -z "$HWC_OPS_SH" ] && [ -z "$_release" ] && command -v uv >/dev/null 2>&1; then
      for _r in $(printf '%s\n' "$_roots" | awk 'NF && !seen[$0]++'); do
        [ -r "$_r/pyproject.toml" ] || continue
        _s=$(cd "$_r" && uv run --frozen --no-sync hwc path ops 2>/dev/null) && [ -r "$_s/ops-lib.sh" ] && { HWC_OPS_SH=$_s; break; }
      done
    fi
  fi
  if [ -z "$HWC_OPS_SH" ]; then
    echo "sp2: hw-console's shell tools (hwc/ops/sh) are not here: run \`uv sync\` in this checkout (a release: prepare it again, \`jobdesk deploy-prepare <sha>\`, which copies them to <release>/.hwc-ops), or set HWC_OPS_SH" >&2
    return 78
  fi
  export HWC_OPS_SH
  if [ -z "${HWC_OPS_FILE:-}" ] && command -v jq >/dev/null 2>&1; then
    for _r in $(printf '%s\n' "$_roots" | awk 'NF && !seen[$0]++'); do
      [ -r "$_r/deploy/ops.json" ] || continue
      HWC_OPS_FILE=$_r/deploy/ops.json
      export HWC_OPS_FILE
      break
    done
  fi
  return 0
}
sp2_hwc_ops || { return 78 2>/dev/null || exit 78; }
[ -z "${SP2_SWAP_PAGES:-}" ] || SP2_PLAT_SWAP_PAGES=${SP2_PLAT_SWAP_PAGES:-$SP2_SWAP_PAGES}  # hwc names it PLAT_SWAP_PAGES
. "$HWC_OPS_SH/plat.sh"
