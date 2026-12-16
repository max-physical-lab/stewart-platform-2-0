# Sourced by hwc's service-host.sh (hwc/ops/sh/service-host.sh) with $svc, $ip, $port and $state set and the service's environment loaded:
# what runs. Sets `module` (run as `uv run --frozen python -m $module`) and the arguments with `set --`.
machine=${SP2_MACHINE:-emu}
if [ "$svc" = camd ]; then
  set -- --bind "$ip" --port "$port"
  [ -z "${SP2_CAM_EXPOSURE_MS:-}" ] || set -- "$@" --exposure-ms "$SP2_CAM_EXPOSURE_MS"
  [ -z "${SP2_CAM_GAIN:-}" ] || set -- "$@" --gain "$SP2_CAM_GAIN"
  [ -z "${SP2_CAM_BALL_EXPOSURE_MS:-}" ] || set -- "$@" --ball-exposure-ms "$SP2_CAM_BALL_EXPOSURE_MS"
  [ -z "${SP2_CAM_BALL_GAIN:-}" ] || set -- "$@" --ball-gain "$SP2_CAM_BALL_GAIN"
  [ -z "${SP2_CAM_BOARD_EXPOSURE_MS:-}" ] || set -- "$@" --board-exposure-ms "$SP2_CAM_BOARD_EXPOSURE_MS"
  [ -z "${SP2_CAM_BOARD_GAIN:-}" ] || set -- "$@" --board-gain "$SP2_CAM_BOARD_GAIN"
  module=vision.camd
else
  set -- "$port" "$ip" --machine "$machine"
  [ -z "${SP2_CAMERA:-}" ] || set -- "$@" --camera "$SP2_CAMERA"
  [ -z "${SP2_TRUTH_BALL:-}" ] || set -- "$@" --truth-ball "$SP2_TRUTH_BALL" # unset: the emulator's ball is the one the host believes (--ball)
  [ -z "${SP2_BALL:-}" ] || set -- "$@" --ball "$SP2_BALL" # unset: the bench's ball (hw/ball.py BENCH), for both hubs
  [ -z "${SP2_STAGE_MAX:-}" ] || set -- "$@" --stage-max "$SP2_STAGE_MAX"
  # Every hub keeps its session's event log (#1003); the wire bytes go beside it for a real machine only (host/served/realsession.py).
  links=${SP2_STATE_DIR:-$state}/links # this hub's own state: SIM's log never lands beside REAL's
  mkdir -p "$links"
  set -- "$@" --log "$links/link-$(date -u +%Y%m%d-%H%M%S).jsonl"
  module=host.server
fi
