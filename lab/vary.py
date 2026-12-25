"""Variants of the production law in the quick simulator: python lab/vary.py "TESTS SEEDS TRUTHS[;TESTS SEEDS TRUTHS…]" NAME… [-j 4]. Each is the text of control/ with the replacements of VARIANTS[NAME]
(lab/variants.py), in a directory of its own (numba's cache goes by the text). One short line a variant."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lab"))
from variants import VARIANTS


def tree(name: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix=f"v-{name}-"))
    for f in subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n"):
        if f and not f.startswith("lab/") and (ROOT / f).is_file():
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, d / f) if f.endswith(".py") else (d / f).symlink_to(ROOT / f)
    (d / "lab").mkdir(exist_ok=True)
    if (ROOT / "web/assets").exists() and not (d / "web/assets/rig.json").exists():  # (made by the bootstrap)
        (d / "web").mkdir(exist_ok=True); shutil.rmtree(d / "web/assets", ignore_errors=True); (d / "web/assets").symlink_to(ROOT / "web/assets")
    for f in (*ROOT.glob("lab/*.py"), *ROOT.glob("lab/machine.pkl"), *ROOT.glob("control/*.py")):
        shutil.copy(f, d / f.relative_to(ROOT))
    for file, old, new in VARIANTS[name]:
        f = d / file
        s = f.read_text()
        assert s.count(old) == 1, (name, file, s.count(old), old)
        f.write_text(s.replace(old, new))
    return d


if __name__ == "__main__":
    j = "4"
    a = sys.argv[1:]
    if "-j" in a:
        i = a.index("-j"); j = a[i + 1]; del a[i:i + 2]
    for name in a[1:]:
        d = tree(name)
        for what in a[0].split(";"):
            r = subprocess.run([sys.executable, "lab/fast.py", "main", *what.split(), "-j", j, "--short", *(["-o", f"{os.environ['OUT']}/{name}-{what.split()[2]}-{what.split()[0]}.jsonl"] if "OUT" in os.environ else [])], cwd=d, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(d)})
            print(f"{name:14}", (r.stdout.strip() or r.stderr[-800:]).replace(" | main", ""), flush=True)
        shutil.rmtree(d)
