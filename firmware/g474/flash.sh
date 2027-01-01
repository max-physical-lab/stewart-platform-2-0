#!/bin/sh
# Flash a controller over USB: the running firmware is told `DFU!` (into the ROM's DFU), then dfu-util writes the image and
# leaves into it. A board already in DFU (BOOT pin, or a dead image) is flashed as is. The image must be the board's
# (target.py): by the serial port's product string, or in DFU by SP2_MACHINE=<stewart|gimbal> and the flash size.
#   sh firmware/g474/flash.sh <firmware.bin>     (build: pio run -d firmware/g474 -e drg_st10 | canable2)
#   sh firmware/g474/flash.sh --read-only <dir>  (a board in DFU: id, option bytes, the whole old firmware; writes nothing)
#   sh firmware/g474/flash.sh --lock-boot <bin>  (CANable2, once, after this image has run: boot flash whatever PB8 says)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
target() { uv run --frozen --no-sync --project "$here/../.." python "$here/target.py" "$@"; }
# --no-port-wait: do not wait for the serial port after the image is written (an image that does not bring one up: firmware/g474/bootdrill.sh)
wait_port=1
if [ "${1:-}" = --no-port-wait ]; then wait_port=0; shift; fi
verb=
case "${1:-}" in --read-only | --lock-boot) verb=${1#--}; shift ;; esac
bin=${1:?usage: flash.sh [--no-port-wait | --lock-boot] <firmware.bin> | --read-only <dir>}
[ "$verb" = read-only ] || [ -f "$bin" ] || { echo "no such file: $bin (pio builds to firmware/g474/.pio/build/<env>/firmware.bin)" >&2; exit 1; }
# dfu-util: the PATH's, else PlatformIO's own (tool-dfuutil: felix has no other; 11-30 a missing one read as "never entered DFU")
dfu=$(command -v dfu-util || echo "$HOME/.platformio/packages/tool-dfuutil/bin/dfu-util")
[ -x "$dfu" ] || { echo "no dfu-util (brew install dfu-util, or pio's tool-dfuutil)" >&2; exit 1; }
in_dfu() { "$dfu" -l 2>/dev/null | grep -q '0483:df11'; }
if [ "$verb" = read-only ]; then
    in_dfu || { echo "no DFU device: hold BOOT while plugging the board in" >&2; exit 1; }
    target read-only "$dfu" "$bin"
    exit
fi
[ "$verb" != lock-boot ] || { target lock-boot "$dfu" "$bin"; exit; }
named=${SP2_MACHINE:-}
machine=$(target image "$bin" "$named")
identified=0
if ! in_dfu; then
    port=$(target port "$machine")
    if [ -z "$port" ]; then # no serial port and no DFU: a boot-looping image enters the ROM's DFU by itself after FW_BOOTLOOP_N watchdog resets (core/fw_bootloop.c, ~3 s)
        i=0
        until in_dfu; do
            i=$((i + 1))
            [ $i -le 60 ] || { echo "no board: neither DFU nor /dev/cu.usbmodem* in 30 s (unplugged? an image that does not loop: the J3 jumper once)" >&2; exit 1; }
            sleep 0.5
        done
    else
        stty -f "$port" 115200 2>/dev/null || true
        printf 'DFU!\n' > "$port" 2>/dev/null || true # the firmware's word (accepted off, in a fault or booting)
        identified=1
    fi
    i=0
    until in_dfu; do
        i=$((i + 1))
        [ $i -le 30 ] || { echo "$port did not enter DFU (the machine on? Release first; no firmware that answers: the J3 jumper once)" >&2; exit 1; }
        sleep 0.2
    done
fi
[ "$identified" = 1 ] || [ -n "$named" ] || { echo "a board in DFU does not say which it is: SP2_MACHINE=$machine sh $0 $bin, if it is the $machine's" >&2; exit 1; }
target fits "$bin" "$machine" "$dfu" "$identified"
# the write is not the caller's to cut (#954: a killed caller or a closed pipe stopped dfu-util half way, the board stayed in DFU): the signals a caller's end brings are ignored (dfu-util inherits that),
# and its words go to a file, not into a pipe that may close; a flash that is cut anyway (SIGKILL, power) leaves a board in DFU, which this script writes again as it is
trap '' HUP INT TERM PIPE
out=$(mktemp "${TMPDIR:-/tmp}/dfu-write.XXXXXX")
rc=0
"$dfu" -a 0 -s 0x08000000:leave -D "$bin" >"$out" 2>&1 || rc=$?
grep -E 'Download done|downloaded successfully|Error|error|No DFU|Could not' "$out" || true
# dfu-util's status alone does not tell: after `:leave` resets the chip its last get_status fails on a good write too, so its success line counts as well (#1089)
if [ "$rc" -ne 0 ] && ! grep -q 'File downloaded successfully' "$out"; then
    tail -n 5 "$out" >&2 || true
    rm -f "$out"
    echo "dfu-util failed (exit $rc) before the write finished: the board may hold the old image or half of one; flash it again with this script" >&2
    exit 1
fi
rm -f "$out"
[ "$wait_port" = 1 ] || { echo "written: no serial port awaited"; exit 0; }
i=0
until ls /dev/cu.usbmodem* >/dev/null 2>&1; do
    i=$((i + 1))
    [ $i -le 25 ] || { echo "flashed, but no serial port came back (press RST)" >&2; exit 1; }
    sleep 0.2
done
echo "running: $(ls /dev/cu.usbmodem* | head -1)"
