# Sourced by hwc's service-host.sh (hwc/ops/sh/service-host.sh) with $svc, $ip, $port and $state set and the service's environment loaded:
# what runs. Sets `module` (run as `uv run --frozen python -m $module`) and the arguments with `set --`.
machine=${SP2_MACHINE:-emu}
# The zeros migration (calcli migrate-zeros, the calibration rewrite): a legacy calibration marker becomes the zeros state. Idempotent: a store that
# names a state already, or has no file yet, is left alone, so every hub start runs it and the first start after the deploy does the work. A failure
# stops the hub from starting (its zeros would be read with the old rules): the hub's wrapper exits 75 and the service does not come up.
if [ "$svc" != camd ]; then
  uv run --frozen python -m host.tools.calcli migrate-zeros || { echo "launch: the zeros migration failed; $svc does not start" >&2; exit 75; }
fi
if [ "$svc" = camd ]; then
  set -- --bind "$ip" --port "$port"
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
