#!/bin/sh
# The boot-loop drill (core/fw_bootloop.c, the acceptance of #808's follow-up): the drill image faults before the USB is up on every boot; the chip must reset by the
# watchdog FW_BOOTLOOP_N times and go into the ROM's DFU by itself, and a good image must then be flashed over it with no person at the board.
#   sh firmware/g474/bootdrill.sh <drill firmware.bin (env drg_st10_bootdrill)> <good firmware.bin (env drg_st10)>
# A board on the bench with the machine off (Release first): the run resets the chip a few times and ends with the good image running. Exit 0 only when the DFU
# device appeared within DFU_S of the drill's start and the good image's serial port came back.
set -eu
drill=${1:?usage: bootdrill.sh <drill.bin> <good.bin>}
good=${2:?usage: bootdrill.sh <drill.bin> <good.bin>}
here=$(dirname "$0")
dfu=$(command -v dfu-util || echo "$HOME/.platformio/packages/tool-dfuutil/bin/dfu-util")
in_dfu() { "$dfu" -l 2>/dev/null | grep -q '0483:df11'; }
DFU_S=${DFU_S:-15} # the loop is FW_BOOTLOOP_N x ~0.5 s of IWDG + a boot each: ~3 s; 15 s is slack, not the expected time
cmp -s "$drill" "$good" && { echo "drill and good image are the same file" >&2; exit 1; }
sh "$here/flash.sh" --no-port-wait "$drill"
t0=$(date +%s)
until in_dfu; do
    [ $(($(date +%s) - t0)) -le "$DFU_S" ] || { echo "FAIL: no DFU device $DFU_S s after the drill image started (the loop did not end in the ROM)" >&2; exit 1; }
    sleep 0.2
done
echo "PASS 1/2: the DFU device came $(($(date +%s) - t0)) s after the drill image started"
sh "$here/flash.sh" "$good"
echo "PASS 2/2: the good image is written and its serial port is back"
