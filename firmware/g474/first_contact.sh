#!/bin/sh
# The first contact with the gimbal's CANable2, which sits on the gimbal's Raspberry Pi: one command, run on a Mac that has
# the repository. It builds the images, takes them to the Pi, has the Pi read and keep the old firmware, copies that backup
# here and compares it, and only then lets the Pi write (first_contact_pi.sh). A person holds the board's BOOT button once,
# for the first seconds; the Pi cuts the USB power itself. The motor supply stays off.
#   sh firmware/g474/first_contact.sh <user@the Pi> [<backup dir here, outside the repository>]
set -eu
pi=${1:?usage: first_contact.sh <user@the Pi> [<backup dir here>]}
mine=${2:-$HOME/files/gimbal-canable2-original}
here=$(cd "$(dirname "$0")" && pwd)
theirs=first-contact # in the Pi user's home
cd "$here"

sh "$here/../../tools/pio.sh" run -d "$here" -e canable2 -e canable2_bootdrill
# the backup is taken once: a copy that is already here goes back to the Pi, so our own firmware is never kept as the old one
COPYFILE_DISABLE=1 tar -cf - flash.sh bootdrill.sh target.py link.ld first_contact_pi.sh machines/*/board.h machines/gimbal/link.ld \
    .pio/build/canable2/firmware.bin .pio/build/canable2_bootdrill/firmware.bin | ssh "$pi" "mkdir -p $theirs && tar -C $theirs -xf -"
if [ -f "$mine/report.txt" ] && ! ssh "$pi" "[ -f $theirs/original/report.txt ]"; then # (a kept one there is root's)
    ssh "$pi" "mkdir -p $theirs/original" && scp -q "$mine"/* "$pi:$theirs/original/"
fi

ssh -t "$pi" "sudo -n sh $theirs/first_contact_pi.sh backup"

mkdir -p "$mine"
scp -q "$pi:$theirs/original/*" "$mine/"
want=$(awk '$1 == "flash.bin:" { print $NF }' "$mine/report.txt")
have=$(shasum -a 256 "$mine/flash.bin" | awk '{ print $1 }')
[ -n "$want" ] && [ "$want" = "$have" ] || { echo "FAIL: the copy in $mine is not the board's flash: nothing written" >&2; exit 1; }
echo "PASS: the old firmware is kept on the Pi ($theirs/original) and here ($mine)"

ssh -t "$pi" "sudo -n sh $theirs/first_contact_pi.sh write"
