#!/bin/sh
# PlatformIO Core for the G474 firmware (issue #168): `sh tools/pio.sh run -d firmware/g474`.
# The core is pinned here and run through uv's tool cache (no hand-made venv under $HOME); the platform, framework and compiler
# are pinned in firmware/g474/platformio.ini. PlatformIO's own package cache (~/.platformio) is shared state, not a project input.
# Bump: change PIO_VERSION, re-run `npm run fw:build`, and update docs/hardware/controller-g474.md (the version line).
set -eu
PIO_VERSION=6.1.19
sh "$(dirname "$0")/core-check.sh"
exec uvx --from "platformio==$PIO_VERSION" pio "$@"
