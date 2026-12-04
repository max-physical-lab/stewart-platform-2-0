#!/bin/sh
# sh tools/vendor-three.sh: web/vendor/three = the three library files the pages load, copied from node_modules/three (the pin in
# package.json's dependencies) with SHA256SUMS beside them. The pages' importmap points at /vendor/three/, so the viewer ships
# exactly the bytes git holds and `npm audit` audits the same version (package.json). After a pin bump: npm install, then this,
# then commit web/vendor/three. tests/test_vendor_three.py checks the copy, the sums and the pin.
# The list is the import closure of web/ and of hw-console's modules (hwc/web: render, viewer, camera, stage); add a file here
# when an import of three/addons reaches a new one (the test names it).
set -eu
cd "$(dirname "$0")/.."
src=node_modules/three
dst=web/vendor/three
files="build/three.core.js build/three.module.js examples/jsm/controls/OrbitControls.js examples/jsm/environments/RoomEnvironment.js examples/jsm/loaders/GLTFLoader.js examples/jsm/postprocessing/Pass.js examples/jsm/utils/BufferGeometryUtils.js examples/jsm/utils/SkeletonUtils.js LICENSE"
rm -rf "$dst"
for f in $files; do mkdir -p "$dst/$(dirname "$f")"; cp "$src/$f" "$dst/$f"; done
(cd "$dst" && shasum -a 256 $files > SHA256SUMS)
echo "vendored three $(sed -n "s/^const REVISION = '\(.*\)';/r\1/p" "$dst/build/three.core.js" "$dst/build/three.module.js") into $dst"
