#!/bin/sh
# jobdesk linux [--out path …] <command …>   (= sh tools/linux-run.sh, declared in .jobdesk.toml with needs = ["linux"]): a command on a rented
# Linux aarch64 node (jobdesk's cloud: Ubuntu 24.04 arm64, the base the felix container had), on the committed tree, in the node's environment
# for this uv.lock. The one way to record or check what only a Linux run can say while the hosted runners are off (GitHub flag 2026-12-03: no
# workflow dispatches): a per-platform golden (tests/goldens/linux-aarch64-openblas), a test that only fails on Linux. --out is jobdesk's: the
# path comes back from the node under design/out/<node>/<short ref>/<path> (tools/run.sh -o), to copy into place and commit.
#   jobdesk linux --out tests/goldens/linux-aarch64-openblas uv run --frozen pytest -q tests/test_g474c_scenarios.py -k out_of_turn --force-regen
#   jobdesk linux uv run --frozen pytest -q tests/test_g474c_scenarios.py
# Until 12-15 it was a container on felix (OrbStack); felix left the executor pool, and the nodes pass the same goldens natively (test_g474c_*).
set -eu
[ "$(uname -s)" = Linux ] || { echo "linux-run: this runs on a Linux node, through jobdesk (jobdesk linux …)" >&2; exit 69; }
[ "${1:-}" != -o ] || { echo "linux-run: -o is jobdesk's --out now: jobdesk linux --out ${2:-PATH} …" >&2; exit 2; }
[ $# -gt 0 ] || { echo "usage: jobdesk linux [--out path …] <command …>" >&2; exit 2; }
exec "$@"
