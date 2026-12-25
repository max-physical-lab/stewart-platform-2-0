"""The law with some of its numbers at other values, all on the same cases: python tune/run.py SPLIT N GROUPS OUT [-j 4] VARIANT…  -> OUT/VARIANT.jsonl (tune/work.py)
VARIANT: base | base~3 (another draw of the camera's noise) | NAME=VALUE | NAMExFACTOR, some of them with + between | cut:NAME (tune/cuts.py)"""
import os, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from table import OF, ROOT, patched, values

DIRS = ("control", "core", "evals", "host", "hw", "kin", "lab", "plant", "probes", "source", "tune", "space", "bench", "firmware", "cad", "rtcore", "deploy", "tools", "camera")


def template() -> Path:
    d = Path(tempfile.mkdtemp(prefix="tune-"))
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    for f in names:
        if f and (ROOT / f).is_file() and f.split("/")[0] in DIRS:
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, d / f) if f.endswith((".py", ".json", ".pkl")) else (d / f).symlink_to(ROOT / f)
    return d


def parse(variant: str) -> tuple[dict, list[str], int]:
    """({number: value}, structural cuts, salt)"""
    text, _, salt = variant.partition("~")
    to, cuts, now = {}, [], values()
    for part in text.split("+"):
        if part == "base":
            continue
        if part.startswith("cut:"):
            cuts.append(part[4:])
            continue
        id, eq, v = part.partition("=")
        if eq:
            to[id] = float(v) if not isinstance(now[id][0], int) else type(now[id][0])(float(v)) if float(v).is_integer() else float(v)
        else:
            id, _, x = part.rpartition("x")
            was = now[id][0]
            to[id] = tuple(q * float(x) for q in was) if isinstance(was, tuple) else was * float(x)
            if isinstance(was, int) and OF[id].origin == "numeric":
                to[id] = int(round(to[id]))
    return to, cuts, int(salt or 0)


def tree(of: Path, variant: str) -> tuple[Path, int]:
    to, cuts, salt = parse(variant)
    d = Path(tempfile.mkdtemp(prefix="tune-"))
    shutil.copytree(of, d, symlinks=True, dirs_exist_ok=True)
    if cuts:
        from cuts import CUTS
        for c in cuts:
            for file, old, new in CUTS[c]:
                s = (d / file).read_text()
                assert s.count(old) == 1, (c, file, s.count(old), old)
                (d / file).write_text(s.replace(old, new))
    for file in {OF[k].file for k in to}:
        (d / file).write_text(patched(file, (d / file).read_text(), to))
    return d, salt


def one(of: Path, variant: str, split: str, n: str, groups: str, out: Path, lo: int = 0) -> str:
    t0 = time.time()
    d, salt = tree(of, variant)
    with open(out / f"{variant.replace(':', '-')}.jsonl", "w") as f:
        r = subprocess.run([sys.executable, "tune/work.py", split, n, str(salt), groups, str(lo)], cwd=d, stdout=f, stderr=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": str(d), "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"})
    shutil.rmtree(d)
    return f"{variant}: {time.time() - t0:.0f} s" + (f" FAILED\n{r.stderr[-1500:]}" if r.returncode else "")


if __name__ == "__main__":
    a, j = sys.argv[1:], 4
    if "-j" in a:
        k = a.index("-j"); j = int(a[k + 1]); del a[k : k + 2]
    split, n, groups, out = a[0], a[1], a[2], Path(a[3])
    if split == "last" and os.environ.get("TUNE_LAST") != "yes":
        sys.exit("the last balls are for the last run")
    out.mkdir(parents=True, exist_ok=True)
    of = template()
    bad = 0
    with ThreadPoolExecutor(j) as ex:
        for line in ex.map(lambda v: one(of, v, split, n, groups, out), a[4:]):
            print(line, flush=True); bad += "FAILED" in line
    shutil.rmtree(of)
    sys.exit(bad > 0)
