# The new tests against the change undone or bent: mutants.sh OUT
set -u
O=$1; F=vision/detect.py; cp $F /tmp/keep.py
run() { printf '%s: ' "$1" >> "$O/mutants"; uv run pytest -q -p no:cacheprovider tests/test_vision_detect.py > "$O/m-$1.log" 2>&1; tail -1 "$O/m-$1.log" >> "$O/mutants"; grep ^FAILED "$O/m-$1.log" | cut -c1-170 >> "$O/mutants"; cp /tmp/keep.py $F; }
run asis
cp bfr/detect_old.py $F; run undone
sed -i 's/^HALO = 0.3/HALO = 0.5/' $F; run halo05
sed -i 's/^HALO = 0.3/HALO = 0.4/' $F; run halo04
sed -i 's/^HALO = 0.3/HALO = 0.2/' $F; run halo02
sed -i 's/^HALO_PX = 5.0/HALO_PX = 2.0/' $F; run px2
sed -i 's/^HALO_PX = 5.0/HALO_PX = 10.0/' $F; run px10
sed -i 's/^        rise, fall = /        near[0, : near.shape[1] \/\/ 2] = 0\n        rise, fall = /' $F; run only_inside
sed -i 's/^        rise, fall = /        near[0, near.shape[1] \/\/ 2 + 1 :] = 0\n        rise, fall = /' $F; run only_outside
sed -i 's/np.where(radial > 0, fall, rise)/np.where(radial > 0, rise, fall)/' $F; run same_sign
