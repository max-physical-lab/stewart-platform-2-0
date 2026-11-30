#!/bin/sh
# Flash the DRG ST-10 over USB, no BOOT0 jumper (it stays on BT0-GND): a running bridge is told `U` (into the ROM's
# DFU), then dfu-util writes the image and leaves into it. A board already in DFU (jumper, or a dead image) is flashed as is.
#   sh firmware/g474/flash.sh <firmware.bin>     (build: pio run -d firmware/g474 -e bridge, or via tools/run.sh -o …)
set -eu
bin=${1:?usage: flash.sh <firmware.bin>}
[ -f "$bin" ] || { echo "no such file: $bin (pio builds to firmware/g474/.pio/build/<env>/firmware.bin)" >&2; exit 1; }
# dfu-util: the PATH's, else PlatformIO's own (tool-dfuutil: felix has no other; 11-30 a missing one read as "never entered DFU")
dfu=$(command -v dfu-util || echo "$HOME/.platformio/packages/tool-dfuutil/bin/dfu-util")
[ -x "$dfu" ] || { echo "no dfu-util (brew install dfu-util, or pio's tool-dfuutil)" >&2; exit 1; }
in_dfu() { "$dfu" -l 2>/dev/null | grep -q '0483:df11'; }
if ! in_dfu; then
    port=$(ls /dev/cu.usbmodem* 2>/dev/null | head -1)
    [ -n "$port" ] || { echo "no board: neither DFU nor /dev/cu.usbmodem*" >&2; exit 1; }
    stty -f "$port" 115200 2>/dev/null || true
    printf 'U\n' > "$port" # the bridge's word
    printf 'DFU!\n' > "$port" 2>/dev/null || true # the production firmware's (off or fault only)
    i=0
    until in_dfu; do
        i=$((i + 1))
        [ $i -le 30 ] || { echo "$port did not enter DFU (not the bridge firmware? use the J3 jumper once)" >&2; exit 1; }
        sleep 0.2
    done
fi
"$dfu" -a 0 -s 0x08000000:leave -D "$bin" 2>&1 | grep -E 'Download done|downloaded successfully|Error|error|No DFU|Could not' || true
i=0
until ls /dev/cu.usbmodem* >/dev/null 2>&1; do
    i=$((i + 1))
    [ $i -le 25 ] || { echo "flashed, but no serial port came back (press RST)" >&2; exit 1; }
    sleep 0.2
done
echo "running: $(ls /dev/cu.usbmodem* | head -1)"
