#!/bin/sh
# sh tools/regen.sh [--check|--list]: regenerate every file the repo derives from its own code (tools/regen.py: the one table).
cd "$(dirname "$0")/.." || exit 2
exec uv run python -I tools/regen.py "$@"
