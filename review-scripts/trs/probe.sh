exec 3>&1
NXV=$1; . review-scripts/trs/tools.sh
t() { a=$(date +%s%N); "$@"; r=$?; echo "T $(( ($(date +%s%N) - a) / 1000000 )) ms rc=$r :: $*" | cut -c1-150 >&3; }
nproc; lsb_release -ds; rustc -V; cargo mutants --version; cargo nextest --version; ls /usr/bin/clang*; clang --version | head -1; id -u; ld.lld --version; which mold
mkdir -p rtcore/.config; printf '[profile.default]\nfail-fast = false\nslow-timeout = { period = "10s", terminate-after = 2 }\n' > rtcore/.config/nextest.toml
cd rtcore
t cargo nextest run --no-run --workspace > $OUT/build.txt 2>&1
t cargo nextest run --workspace > $OUT/run1.txt 2>&1; tail -5 $OUT/run1.txt
t cargo nextest run -p sp2-core > $OUT/run2.txt 2>&1; tail -5 $OUT/run2.txt
t cargo mutants --list --json --diff -p sp2-core > $OUT/core.json; t cargo mutants --list --json --diff -p sp2-daemon > $OUT/daemon.json
for f in tick modes gyro; do
  sed -i '1s/^/\/\/ x\n/' crates/sp2-core/src/engine/$f.rs
  t cargo nextest run --no-run -p sp2-core > $OUT/inc-$f.txt 2>&1; tail -2 $OUT/inc-$f.txt
done
git checkout -q -- .
t cargo mutants --in-place --no-shuffle -p sp2-core -f 'crates/sp2-core/src/engine/tick/brake.rs' --shard 1/12 --test-tool nextest -o $OUT/m > $OUT/mut.txt 2>&1; tail -20 $OUT/mut.txt
cd ../firmware/g474; t make -j4 build/fwtest > $OUT/fw.txt 2>&1; t build/fwtest; t make -j4 asan > $OUT/fwasan.txt 2>&1; tail -1 $OUT/fwasan.txt; cd ../..
uvx --from universalmutator mutate --help > $OUT/um.txt 2>&1; head -5 $OUT/um.txt
apt-cache policy clang-18 clang-19 clang-20 2>/dev/null | head -12
true
