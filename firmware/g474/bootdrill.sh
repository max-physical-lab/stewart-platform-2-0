#!/bin/sh
# The boot-loop drill (core/fw_bootloop.c, the acceptance of #808's follow-up): the drill image faults before the USB is up on every boot; the chip must reset by the
# watchdog FW_BOOTLOOP_N times and go into the ROM's DFU by itself, and a good image must then be flashed over it with no person at the board.
#   sh firmware/g474/bootdrill.sh <drill firmware.bin (env drg_st10_bootdrill)> <good firmware.bin (env drg_st10)>
# The board is SP2_BUILD_MACHINE's (default stewart; the gimbal's images: envs canable2_bootdrill, canable2).
# A board on the bench with the machine off (Release first): the run resets the chip a few times and ends with the good image running. Which way the board went is printed:
#   PASS 1/2 (breaker): the DFU device appeared within DFU_S of the drill's start: the breaker did its job; PASS 2/2 follows when the good image's serial port is back.
#   FAIL (fallback): the serial port appeared first: the breaker did not fire and the drill's own escape (core/fw_bootdrill.h: it stops faulting after FW_BOOTDRILL_MAX boots)
#     booted the image normally; the exit status is 1.
#   FAIL (neither): neither came within DFU_S: the board is not answering at all (unplugged? the host's port?): the only case that may need a person.
# Both images are checked before anything is written. From the drill image's write until the good image's, however the run ends (a failed step, FAIL, Ctrl-C, TERM, a
# closed terminal or pipe) the good image is written back, no person needed (#1090, #1128); only SIGKILL or a power cut escapes that: then run flash.sh with it.
set -eu
drill=${1:?usage: bootdrill.sh <drill.bin> <good.bin>}
machine=${SP2_BUILD_MACHINE:-stewart}
good=${2:?usage: bootdrill.sh <drill.bin> <good.bin>}
here=$(dirname "$0")
dfu=$(command -v dfu-util || echo "$HOME/.platformio/packages/tool-dfuutil/bin/dfu-util")
in_dfu() { "$dfu" -l 2>/dev/null | grep -q '0483:df11'; }
have_port() { [ -n "$(${SP2_PYTHON:-uv run --frozen --no-sync --project "$here/../.." python} "$here/target.py" port "$machine" 2>/dev/null)" ]; }
DFU_S=${DFU_S:-90} # the first drill took 35.5 s (twice: 35.63, 35.50), not the modelled ~3.5 s: the ROM's DFU leaves the IWDG at /256 (a 32.8 s dog) and the first fault waited for it, 32.8 + 4 x 0.5 s (#892).
# firmware/g474/src/hal_halt.c now writes the 512 ms period itself, so ~3.5 s is the expectation again; 90 s still covers an image without that (2.5x the measured 35.5 s). The path is told by what appears first, not by the time.
for image in "$drill" "$good"; do [ -f "$image" ] || { echo "no such file: $image (nothing written)" >&2; exit 1; }; done
cmp -s "$drill" "$good" && { echo "drill and good image are the same file" >&2; exit 1; }
export SP2_BUILD_MACHINE="$machine" # (the drill's images and board)
restore() { # the EXIT trap while the drill image may be on the board
    status=$?
    set +e                 # (a closed pipe fails the echoes, never the write)
    trap '' HUP INT TERM PIPE # nor does a second Ctrl-C cut the write back
    [ "$status" -ne 0 ] || status=1
    echo "writing the good image back" >&2
    t=$(date +%s) # an interrupted drill image may still be looping towards DFU
    until in_dfu || have_port || [ $(($(date +%s) - t)) -ge "$DFU_S" ]; do sleep 0.2; done
    if sh "$here/flash.sh" "$good" >&2; then
        echo "the good image is flashed back (no person needed)" >&2
    else
        echo "the good image could NOT be flashed back (see above), the board may hold the drill image; run: sh $here/flash.sh $good" >&2
    fi
    exit "$status"
}
trap restore EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 141' PIPE
trap 'exit 143' TERM
sh "$here/flash.sh" --no-port-wait "$drill" || { echo "FAIL: the drill image was not written, so there is no drill" >&2; exit 1; }
t0=$(date +%s)
gone=0 # the board's serial port has been absent at least once since the drill started: a port that appears after that is the drill image booting normally
path=
until [ -n "$path" ]; do
    if in_dfu; then
        path=breaker
    elif have_port; then
        [ "$gone" = 1 ] && path=fallback
    else
        gone=1
    fi
    [ -n "$path" ] && break
    [ $(($(date +%s) - t0)) -le "$DFU_S" ] || { echo "FAIL (neither): no DFU device and no serial port $DFU_S s after the drill image started (the board does not answer: unplugged? a person may be needed)" >&2; exit 1; }
    sleep 0.2
done
if [ "$path" = fallback ]; then
    echo "FAIL (fallback): the serial port came back $(($(date +%s) - t0)) s after the drill image started, before any DFU device: the breaker did NOT fire (counting, reset flags or the ROM jump) and the drill's own escape booted the image normally" >&2
    exit 1
fi
echo "PASS 1/2 (breaker): the DFU device came $(($(date +%s) - t0)) s after the drill image started"
sh "$here/flash.sh" "$good"
trap - EXIT
echo "PASS 2/2: the good image is written and its serial port is back"
