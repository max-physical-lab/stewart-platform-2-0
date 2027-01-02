#!/bin/sh
# PlatformIO for the G474 firmware: `sh tools/pio.sh run -d firmware/g474` (the sources and the pinned Core: hwc's, linked here).
set -eu
sh "$(dirname "$0")/core-link.sh"
exec sh "$(dirname "$0")/../firmware/g474/pio.sh" "$@"
