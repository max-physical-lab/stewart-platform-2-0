#!/bin/sh
# P1.10 switchover, staged (10 §3.2/§4): see tools/p110_runner.py. Usage: tools/p110.sh [--machine felix|emu] [--hub HUB] [--continue STAGE]
set -e
cd "$(dirname "$0")/.."
exec uv run python tools/p110_runner.py "$@"
