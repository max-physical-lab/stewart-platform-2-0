#!/bin/sh
# The boot-loop drill (core/fw_bootloop.c, the acceptance of #808's follow-up): the drill image faults before the USB is up on every boot; the chip must reset by the
# watchdog FW_BOOTLOOP_N times and go into the ROM's DFU by itself, and a good image must then be flashed over it with no person at the board.
#   sh firmware/g474/bootdrill.sh <drill firmware.bin (env drg_st10_bootdrill)> <good firmware.bin (env drg_st10)>
# A board on the bench with the machine off (Release first): the run resets the chip a few times and ends with the good image running. Which way the board went is printed:
#   PASS 1/2 (breaker): the DFU device appeared within DFU_S of the drill's start: the breaker did its job; PASS 2/2 follows when the good image's serial port is back.
#   FAIL (fallback): the serial port appeared first: the breaker did not fire and the drill's own escape (core/fw_bootdrill.h: it stops faulting after FW_BOOTDRILL_MAX boots)
#     booted the image normally; the good image is flashed back (no person needed either way) and the exit status is 1.
#   FAIL (neither): neither came within DFU_S: the board is not answering at all (unplugged? the host's port?): the only case that may need a person.
# Both images are checked before anything is written. A drill image that does not write ends the run there (no drill), and the good image is written at once: a
# write cut part way leaves the board in DFU, where it can still be written with no person (#1090).
set -eu
drill=${1:?usage: bootdrill.sh <drill.bin> <good.bin>}
good=${2:?usage: bootdrill.sh <drill.bin> <good.bin>}
here=$(dirname "$0")
dfu=$(command -v dfu-util || echo "$HOME/.platformio/packages/tool-dfuutil/bin/dfu-util")
in_dfu() { "$dfu" -l 2>/dev/null | grep -q '0483:df11'; }
have_port() { ls /dev/cu.usbmodem* >/dev/null 2>&1; }
DFU_S=${DFU_S:-90} # the first drill took 35.5 s (twice: 35.63, 35.50), not the modelled ~3.5 s: the ROM's DFU leaves the IWDG at /256 (a 32.8 s dog) and the first fault waited for it, 32.8 + 4 x 0.5 s (#892).
# firmware/g474/src/hal_halt.c now writes the 512 ms period itself, so ~3.5 s is the expectation again; 90 s still covers an image without that (2.5x the measured 35.5 s). The path is told by what appears first, not by the time.
for image in "$drill" "$good"; do [ -f "$image" ] || { echo "no such file: $image (nothing written)" >&2; exit 1; }; done
cmp -s "$drill" "$good" && { echo "drill and good image are the same file" >&2; exit 1; }
if ! sh "$here/flash.sh" --no-port-wait "$drill"; then
    echo "FAIL: the drill image was not written, so there is no drill; writing the good image" >&2
    sh "$here/flash.sh" "$good" >&2 && echo "the good image is flashed back (no person needed)" >&2 || echo "the good image could NOT be flashed back (see above): write it with flash.sh before any power cycle" >&2
    exit 1
fi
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
    sh "$here/flash.sh" "$good" >&2 && echo "the good image is flashed back (no person needed)" >&2 || echo "the good image could NOT be flashed back: the board runs the drill image with its serial port up: DFU! reaches it" >&2
    exit 1
fi
echo "PASS 1/2 (breaker): the DFU device came $(($(date +%s) - t0)) s after the drill image started"
sh "$here/flash.sh" "$good"
echo "PASS 2/2: the good image is written and its serial port is back"
