#!/bin/bash
echo "up${1:+ $*}" >> "$STUB_EVENTS"
case "${1:-}" in
  -t) case "$2" in  # the box of that size comes up: its shape lands where cloud-up leaves it
        c8g.16xlarge) echo 64 > "$SP2_CLOUD_STATE/vcpu"; echo 128 > "$SP2_CLOUD_STATE/mem"; echo "$2" > "$SP2_CLOUD_STATE/type" ;;
        c8g.4xlarge) echo 16 > "$SP2_CLOUD_STATE/vcpu"; echo 32 > "$SP2_CLOUD_STATE/mem"; echo "$2" > "$SP2_CLOUD_STATE/type" ;;
      esac ;;
  --check) [ ! -e "$STUB_STATE/down" ] || exit 1  # (the box's uptime in s, when the test set one; exit 4: it answers but has no needrestart override)
           { [ ! -e "$STUB_STATE/uptime" ] || cat "$STUB_STATE/uptime"; }; [ ! -e "$STUB_STATE/nooverride" ] || exit 4 ;;
  "") [ -e "$STUB_STATE/budget" ] && { echo "cloud-up: refused: the estimated spend \$10.00 has reached the \$10 budget (CLOUD_CAP)" >&2; exit 1; }
      [ -e "$STUB_STATE/quota" ] && { echo "An error occurred (MaxSpotInstanceCountExceeded) when calling RunInstances" >&2; exit 1; }
      [ ! -e "$STUB_STATE/stay" ] || exit 1  # a plain `up` starts a stopped box (fails while it "stays" gone)
      rm -f "$STUB_STATE/down" "$STUB_STATE/nooverride" ;;  # and runs the prep on the box: the override is there after it
esac
