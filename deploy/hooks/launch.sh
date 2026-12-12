# Sourced by hwc's service-host.sh (hwc/ops/sh/service-host.sh) with $svc, $ip, $port and $state set and the service's environment loaded:
# what runs. Sets `module` (run as `uv run --frozen python -m $module`) and the arguments with `set --`.
machine=${SP2_MACHINE:-emu}
if [ "$svc" = camd ]; then
  set -- --bind "$ip" --port "$port"
  module=vision.camd
else
  set -- "$port" "$ip" --machine "$machine"
  [ -z "${SP2_CAMERA:-}" ] || set -- "$@" --camera "$SP2_CAMERA"
  set -- "$@" --ball "${SP2_BALL:-tennis}" # the ball on the bench, for both hubs: a SIM balance run predicts the REAL one (#781)
  [ -z "${SP2_STAGE_MAX:-}" ] || set -- "$@" --stage-max "$SP2_STAGE_MAX"
  case $machine in
  real*)
    mkdir -p "$state/links"
    set -- "$@" --log "$state/links/link-$(date -u +%Y%m%d-%H%M%S).jsonl"
    ;;
  esac
  module=host.server
fi
