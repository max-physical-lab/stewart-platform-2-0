#!/bin/sh
# first_contact.sh's half on the Pi, as root: `backup` reads the board and writes nothing to it; `write` flashes it and proves
# it boots. Ways back, before anything is written: the ROM's DFU (BOOT held at power-up) is in the chip and cannot be
# overwritten, the board is in it when it is first written, and its whole old flash is kept. To put that back:
#   dfu-util -a 0 -s 0x08000000:leave -D original/flash.bin
# An image that loops or brings up no USB returns to that DFU by itself (core/fw_bootloop.c), which the drill proves on this
# board while the person is still there.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
export SP2_BUILD_MACHINE=gimbal SP2_PYTHON=python3
good=$here/.pio/build/canable2/firmware.bin
drill=$here/.pio/build/canable2_bootdrill/firmware.bin
usb=/sys/bus/usb/devices
die() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "PASS: $*"; }
target() { python3 "$here/target.py" "$@"; }
in_dfu() { dfu-util -l 2>/dev/null | grep -q '0483:df11'; }
have_port() { [ -n "$(target port gimbal 2>/dev/null)" ]; }
# <seconds> <what is awaited> <command...>: until the command succeeds
await() {
    limit=$(($(date +%s) + $1))
    what=$2
    shift 2
    until "$@"; do
        [ "$(date +%s)" -lt "$limit" ] || die "no $what"
        sleep 0.5
    done
}
# <1 off | 0 on>: every port of the Pi's two onboard hubs, which switch their power only all together
ports() {
    for port in "$usb"/1-1:1.0/1-1-port*/disable "$usb"/2-0:1.0/usb2-port*/disable; do echo "$1" >"$port"; done
}
power_cycle() {
    ports 1
    sleep 3
    ports 0
}

# GPIO17 is only ever read here; nothing else of the Pi (its fan, its services) is touched
motor_off() { pinctrl get 17 | grep -q '| lo' || die "the motor supply (GPIO17) is on"; }
motor_off
# the power cut takes every USB device with it: only the board may be there
for device in "$usb"/*; do
    [ -f "$device/idVendor" ] || continue
    id=$(cat "$device/idVendor"):$(cat "$device/idProduct")
    case $id in 1d6b:* | 2109:3431 | 16d0:117e | 0483:5740 | 0483:df11) ;; *) die "another USB device would lose power: $id" ;; esac
done
command -v dfu-util >/dev/null || apt-get install -y dfu-util
trap 'ports 0' EXIT
trap 'exit 1' HUP INT TERM
ports 0 # (a run that was killed in a power cut left them off)
sleep 2

# BOOT is read at power-up, so the Pi cycles the power until the held button shows
enter_dfu() {
    in_dfu && return
    echo ">> press the board's BOOT button and keep holding it"
    n=0
    until in_dfu; do
        n=$((n + 1))
        [ $n -le 20 ] || die "no DFU device (is BOOT held? does the port's power really go off?)"
        power_cycle
        sleep 3
    done
    echo ">> DFU: let go of BOOT"
}

case ${1:-} in
backup)
    [ ! -f "$here/original/report.txt" ] || { pass "the old firmware is already kept"; exit 0; }
    ! have_port || die "the board already runs our firmware and there is no backup of the old one"
    echo "USB as it is now:"
    lsusb
    enter_dfu
    # listing, flash size, IDCODE, option bytes (read protection off), the whole old firmware
    sh "$here/flash.sh" --read-only "$here/original" || die "identify and backup"
    pass "identified and backed up"
    ;;
write)
    [ -f "$here/original/report.txt" ] || die "no backup: nothing is written"
    have_port || enter_dfu
    sh "$here/flash.sh" "$good" || die "first flash"
    sleep 1
    target booted gimbal || die "first boot"
    pass "flashed and booted"
    # the two ways back with no person, proven while one is still there: DFU! by software, and the watchdog's boot loop
    sh "$here/flash.sh" "$good" || die "soft reset 1"
    sleep 1
    target booted gimbal || die "boot after soft reset 1"
    sh "$here/bootdrill.sh" "$drill" "$good" || die "watchdog reset drill"
    sleep 1
    target booted gimbal || die "boot after the drill"
    pass "the board recovers with no person: the person may go"
    for n in 2 3 4 5 6 7 8 9 10; do
        sh "$here/flash.sh" "$good" || die "soft reset $n"
        sleep 1
        target booted gimbal || die "boot after soft reset $n"
    done
    pass "10 soft resets"
    for n in 1 2 3 4 5 6 7 8 9 10; do
        power_cycle
        await 20 "serial port after the power cut" have_port
        sleep 1
        target booted gimbal cold || die "cold boot $n"
    done
    pass "10 cold boots"
    ;;
*) die "usage: first_contact_pi.sh backup|write" ;;
esac
motor_off
