#!/bin/sh
# review probes (not for main): sh tools/cz1.sh probe K | mut ID...
export SP2_NO_JOBDESK='cloud session: no jobdesk'
what=$1; shift
case $what in
  probe) uv run pytest -q -s -rA -p no:cacheprovider -m 'not timing' tests/test_cz1_probe.py -k "$(echo $1 | sed 's,_or_, or ,g')" > "${OUT:-.}/full.txt" 2>&1; grep -E 'PROBE P[0-9]|^(PASSED|FAILED|ERROR|E  )|passed|failed' "${OUT:-.}/full.txt" | cut -c1-1200 ;;
  mut) uv run python tools/cz1_mutants.py "$@" ;;
  emu) uv run python - "$@" <<'PY'
import subprocess, sys
from pathlib import Path
src = Path("tools/cz1_mutants.py").read_text().split("def one")[0]
ns = {}
exec(src, ns)
for i, f, a, b in ns["M"]:
    if i not in sys.argv[1:]:
        continue
    old = Path(f).read_text()
    Path(f).write_text(old.replace(a, b))
    try:
        r = subprocess.run(["uv", "run", "pytest", "-q", "-x", "-p", "no:cacheprovider", "tests/test_cal_sync.py", "-k", "still_for_a_second"], capture_output=True, text=True)
    finally:
        Path(f).write_text(old)
    print("EMU MUTANT", i, "SURVIVED" if r.returncode == 0 else "killed", r.returncode, [x[:250] for x in r.stdout.splitlines() if x.startswith(("FAILED", "E  "))][:3], flush=True)
PY
  ;;
esac
