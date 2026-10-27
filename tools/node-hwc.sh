#!/bin/sh
# sh tools/node-hwc.sh <node args…>: node with hwc's resolver hook (the pages' importmap entry "hwc/" for node), for a
# script that imports the pages' modules (tests/scene_hash.mjs). `--test …` is tools/node-test.sh.
cd "$(dirname "$0")/.." || exit 2
resolver=$(uv run hwc path resolver) || exit
export HWC_WEB=$(dirname "$resolver")
exec node --import "$resolver" "$@"
