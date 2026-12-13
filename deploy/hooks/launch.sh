# Sourced by hwc's service-host.sh (hwc/ops/sh/service-host.sh) with $svc, $ip, $port and $state set and the service's environment loaded:
# what runs. Sets `module` (run as `uv run --frozen python -m $module`) and the arguments with `set --`.
machine=${SP2_MACHINE:-emu}
if [ "$svc" = camd ]; then
  set -- --bind "$ip" --port "$port"
  module=vision.camd
else
  set -- "$port" "$ip" --machine "$machine"
  [ -z "${SP2_CAMERA:-}" ] || set -- "$@" --camera "$SP2_CAMERA"
  [ -z "${SP2_TRUTH_BALL:-}" ] || set -- "$@" --truth-ball "$SP2_TRUTH_BALL" # unset: the emulator's ball is the one the host believes (--ball)
  [ -z "${SP2_BALL:-}" ] || set -- "$@" --ball "$SP2_BALL" # unset: the bench's ball (hw/ball.py BENCH), for both hubs
  [ -z "${SP2_STAGE_MAX:-}" ] || set -- "$@" --stage-max "$SP2_STAGE_MAX"
  case $machine in
  real*)
    mkdir -p "$state/links"
    set -- "$@" --log "$state/links/link-$(date -u +%Y%m%d-%H%M%S).jsonl"
    ;;
  esac
  module=host.server
fi
