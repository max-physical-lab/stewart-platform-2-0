#!/bin/sh
# A planned G474 reset, the one way (#938): settle the plate, stop the real hub, flash, start the hub, wait for it to be up.
# Which image may be flashed now: the row of this script in docs/hardware/controller-g474.md (a hold stands there until the leg-stick test on REAL has passed, #341).
#   sh tools/fw-flash.sh <firmware.bin>     (the caller's env: UV_PROJECT_ENVIRONMENT / SP2_STATE_DIR of the deploy, as for any host.client)
#   sh tools/fw-flash.sh                    (no image: finish a flash that was cut: its recorded image is written again and the hub started)
# The image needs its `<image>.fw_id` beside it (extra.py writes it after the build; its sha256 must be the image's): a successful flash pins meta.fw to that id, before the hub starts (#1564); none or stale = refused, exit 2, nothing moved.
# Exit: the flasher's status; 1 too when the hub did not come back (launchd did not start it, or never motor on with no fault) | 2 usage | 3 the bench is another's, or a person took it over from the caller's job: nothing written.
# Every reset cuts the drives' supply, so a plate still holding or still sagging then sags unseen and its whole turns cannot be told apart (the
# hub's `fw settle`, host/session/settle.py: release, wait for rest, write the pose), after a move home when the drives are on (gravity's torque on the
# legs is lowest there: #938's 10.3 deg sag was from a sweep pose; the gearbox holds a released plate, backlash at home <= 0.7 deg). Settling is a
# step, not a gate: with no live hub (or one that refuses) the flash goes on and the line says NOT SETTLED. The hub is stopped for the flash and started after it only when launchd had it loaded.
# The reset is the flasher's (firmware/g474/flash.sh; SP2_FLASHER overrides it for the tests); the hub restores the supply itself afterwards (#912).
# A flash must not depend on its caller (#954: a caller killed mid-write cut the DFU write and left the hub stopped): from the hub's stop to its start the work runs
# in a session of its own with HUP INT TERM PIPE ignored and its words in a log, and this script only follows the log. A caller that dies leaves the flash to finish and the hub to start;
# a worker that is itself killed (SIGKILL, power) leaves the pending note, and the next `sh tools/fw-flash.sh` finishes the job (the hub is then ours to start, launchd not having it).
set -u
root=$(cd "$(dirname "$0")/.." && pwd)
self=$root/tools/fw-flash.sh
cd "$root" || exit 2
worker=0
if [ "${1:-}" = --run ]; then
    worker=1
    shift
fi
bin=${1:-}
hub=${SP2_HUB:-real}
label=gui/$(id -u)/com.stewart2.real
plist=$HOME/Library/LaunchAgents/com.stewart2.real.plist
# The pin (host.cal.fwpin) reads its state dir from the environment alone: unset, it lands in the deploy's design/out (#1566). The hub's plist is the record of it.
export SP2_BUILD_MACHINE=stewart # the only board this script is for (firmware/g474/flash.sh matches image and board to it)
if [ -z "${SP2_STATE_DIR:-}" ]; then
    SP2_STATE_DIR=$(plutil -extract EnvironmentVariables.SP2_STATE_DIR raw -o - "$plist" 2>/dev/null) || SP2_STATE_DIR=
    [ -n "$SP2_STATE_DIR" ] || {
        echo "SP2_STATE_DIR is unset and $plist names no state dir: refused before anything moved (export SP2_STATE_DIR, the hub's state dir, and retry)" >&2
        exit 2
    }
    export SP2_STATE_DIR
fi
poll=${SP2_FLASH_POLL:-3}
state=$SP2_STATE_DIR/fw-flash
pend=$state/pending # the image of a flash that began and has not ended: the hub is stopped for it
log=$state/last.log
C() { uv run --frozen --no-sync python -m host.client --hub "$hub" "$@" --full 2>&1 | tail -1; } # (--full: the short reply is free to change, #997)

# the image's FW_ID: extra.py writes `<image>.fw_id` ("<id> <sha256>") once the image is built. It counts only when its sha256 is this image's
# (a sidecar of another build, or none, is not this image's id): the id is printed, else the caller refuses before anything moves
fw_id_of() {
    [ -f "$1.fw_id" ] && [ -f "$1" ] || return 1
    read -r id want <"$1.fw_id" || return 1
    case "$id" in 0x????????) ;; *) return 1 ;; esac
    case "${id#0x}" in *[!0123456789abcdefABCDEF]*) return 1 ;; esac
    [ -n "$want" ] || return 1
    got=$(shasum -a 256 <"$1") || return 1
    [ "${got%% *}" = "$want" ] || return 1
    echo "$id"
}
# meta.fw := the image's FW_ID, after a successful flash and before the hub starts (#1564). A failure leaves meta.fw as it was: the hub then refuses the board (fail-closed)
pin_fw() {
    id=$(fw_id_of "$1") || { echo "meta.fw NOT pinned: no valid $1.fw_id" >&2; return 1; }
    uv run --frozen --no-sync python -m host.cal.fwpin "$id" "$1" || { echo "meta.fw NOT pinned: the hub will refuse this board" >&2; return 1; }
}

settle_plate() {
    st=$(C status)
    case "$st" in
    *'"power": "on"'*) # (drives on: home first; a refused or failed move does not stop the rest)
        m=$(C --timeout 180 move --target home)
        case "$m" in *'"ok": true'*) echo "moved home" ;; *) echo "NOT HOME: ${m:-no answer}" ;; esac
        ;;
    esac
    r=$(C --timeout 40 fw settle)
    case "$r" in
    *'"settled": true'*) echo "settled: $(echo "$r" | cut -c1-600)" ;;
    *) echo "NOT SETTLED: ${r:-no answer} (the flash goes on)" ;;
    esac
}

# the hub's stop, the write, the hub's start (the worker: nothing in here may depend on whoever started it)
flash_and_restart() {
    trap '' HUP INT TERM PIPE
    image=
    if [ -n "$bin" ]; then
        # The build can replace both source files while the hub is stopping.
        # macOS TMPDIR ends in "/": without stripping it the staged path has "//"
        tmp_root=${TMPDIR:-/tmp}
        tmp_root=${tmp_root%/}
        stage_dir=$(mktemp -d "$tmp_root/sp2-fw.XXXXXX") || {
            echo "cannot stage the firmware image; check TMPDIR and retry" >&2
            return 1
        }
        trap 'rm -rf -- "$stage_dir"' EXIT
        image=$stage_dir/${bin##*/}
        if [ ! -f "$bin" ] || [ ! -f "$bin.fw_id" ] ||
            ! cp -- "$bin" "$image" || ! cp -- "$bin.fw_id" "$image.fw_id" || ! fw_id_of "$image" >/dev/null; then
            echo "no valid FW_ID for $bin: restore its matching $bin.fw_id and retry, or run sh tools/fw-flash.sh <firmware.bin> with a known image" >&2
            return 2
        fi
    fi
    uv run --frozen --no-sync python -m host.session.holding check || return $? # the hub that refuses a job which lost the bench is about to be stopped
    mkdir -p "$state"
    booted_out=0
    stale=0
    down= # why the hub is not back up: the run then fails even when the flash did not (#1089)
    if [ -f "$pend" ]; then
        stale=1
        booted_out=1
        echo "an earlier flash was cut (image $(cat "$pend")): this one ends with the hub started"
    fi
    if launchctl print "$label" >/dev/null 2>&1; then
        # Preserve an earlier interrupted write until the new write is safe to start.
        [ "$stale" = 1 ] || echo "${bin:-}" >"$pend"
        if launchctl bootout "$label"; then
            booted_out=1
        else
            echo "hub stop failed; firmware not written; check hub and rerun sh tools/fw-flash.sh with the image" >&2
            return 1
        fi
    fi
    i=0
    while :; do
        pgrep -f "host.server 8731" >/dev/null 2>&1
        found=$?
        case "$found" in
        1) break ;;
        0)
            if [ "$i" -ge 30 ]; then
                echo "hub still running; firmware not written; stop it and rerun sh tools/fw-flash.sh with the image" >&2
                return 1
            fi
            i=$((i + 1))
            sleep 0.5
            ;;
        *) echo "cannot check whether hub stopped; firmware not written; check hub and rerun sh tools/fw-flash.sh with the image" >&2; return 1 ;;
        esac
    done
    if [ "$stale" = 1 ] && [ -n "$bin" ]; then
        echo "$bin" >"$pend"
    fi

    if [ -n "$image" ]; then
        sh "${SP2_FLASHER:-firmware/g474/flash.sh}" "$image"
        rc=$?
        [ $rc -ne 0 ] || pin_fw "$image" || rc=1 # the pin is part of the flash: before the hub starts, so the hub never meets the new board with the old pin
    else
        echo "the interrupted flash's image is gone: not written again; flash a known image: sh tools/fw-flash.sh <firmware.bin> (the board may hold half an image)" >&2
        rc=1
    fi

    if [ "$booted_out" = 1 ]; then
        sleep "$poll"
        if launchctl bootstrap "gui/$(id -u)" "$plist"; then
            rm -f "$pend"
        else
            down="launchd did not start it"
            echo "the hub did not start again: launchctl bootstrap $plist (sh tools/fw-flash.sh tries again)" >&2
        fi
        s=
        healthy=
        i=0
        while [ $i -lt 40 ]; do
            i=$((i + 1))
            sleep "$poll"
            s=$(C status)
            case "$s" in *'"motor": "on"'*'"fault": null'*) healthy=1 && break ;; esac
        done
        echo "hub after the flash: $(echo "$s" | cut -c1-300)"
        [ -n "$healthy" ] || down=${down:-never motor on with no fault}
    fi
    if [ -n "$down" ]; then
        echo "the hub is not healthy after the flash: $down" >&2
        [ $rc -ne 0 ] || rc=1
    fi
    return $rc
}

if [ $worker = 1 ]; then
    flash_and_restart
    exit $?
fi

if [ -z "$bin" ]; then # no image: a cut flash's, as recorded
    [ -f "$pend" ] || {
        echo "usage: sh tools/fw-flash.sh <firmware.bin> (no flash was cut: nothing to finish)" >&2
        exit 2
    }
    bin=$(cat "$pend")
    [ -f "$bin" ] || bin=
    echo "finishing the cut flash: image ${bin:-gone}"
else
    fw_id_of "$bin" >/dev/null || {
        echo "no valid FW_ID for $bin (no $bin.fw_id, or its sha256 is not this image's: build with firmware/g474 extra.py): refused before anything moved, meta.fw unchanged" >&2
        exit 2
    }
    sh tools/core-link.sh || exit 2
    # uv.lock: another pin may install a core older than the image. A failed rebuild leaves the last image and its sidecar, consistent with each other: only the build inputs' mtimes show it is stale (#1280).
    stale_inputs=$(find firmware/g474/core/ firmware/g474/machines/stewart firmware/g474/src firmware/g474/include firmware/g474/link.ld firmware/g474/platformio.ini \
        firmware/g474/extra.py firmware/g474/fwid.py uv.lock -newer "$bin" | head -3)
    [ -z "$stale_inputs" ] || {
        echo "$bin is older than its build inputs ($(echo $stale_inputs)): rebuild it with pio run -d firmware/g474 -e drg_st10; refused before anything moved" >&2
        exit 2
    }
    uv run --frozen --no-sync python firmware/g474/target.py image "$bin" stewart >/dev/null || exit 2 # another machine's image: refused before the plate moves
    settle_plate
fi

mkdir -p "$state"
: >"$log"
# the worker: its own session (macOS has no setsid(1): perl's, as tools/felix-job.sh), stdin from /dev/null, its words in the log; this process follows the log and waits for it
perl -MPOSIX -e 'POSIX::setsid() or die "setsid: $!\n"; exec @ARGV' sh "$self" --run "$bin" </dev/null >>"$log" 2>&1 &
pid=$!
echo "flash log: $log"
off=1
show() { # the log's new bytes
    n=$(wc -c <"$log")
    if [ "$n" -ge "$off" ]; then
        tail -c +"$off" "$log" | head -c $((n - off + 1))
        off=$((n + 1))
    fi
}
while kill -0 "$pid" 2>/dev/null; do
    show
    sleep 0.2
done
wait "$pid"
rc=$?
show
exit $rc
