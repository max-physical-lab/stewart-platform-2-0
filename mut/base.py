"""One shard of the unpatched tests: python mut/base.py I K plain|cov (files: mut/union.txt). Durations, reds; cov: which test runs which faulted line."""
import gzip, json, os, pathlib, subprocess, sys, xml.etree.ElementTree as ET
i, k, how = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
out = pathlib.Path(os.environ["OUT"])
files = pathlib.Path("mut/union.txt").read_text().split()[i::k]
env = {**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk", "COVERAGE_CORE": "ctrace"}
cmd = ["uv", "run", *(["--with", "coverage", "--with", "pytest-cov"] if how == "cov" else []), "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-m", "not timing", "-n", "4", "--dist", "loadfile", "--timeout", "120", "-o", "junit_family=xunit1", f"--junitxml={out}/j.xml"]
if how == "cov":
    want = json.loads(pathlib.Path("mut/lines.json").read_text())
    pathlib.Path("/tmp/covrc").write_text("[run]\ninclude =\n" + "".join(f"    {f}\n" for f in want))
    cmd += ["-p", "mutaudit"]; env |= {"PYTHONPATH": "mut", "MUTAUDIT": "/tmp/audit.txt"}
    cmd += ["--cov", "--cov-config=/tmp/covrc", "--cov-context=test", "--cov-report="]
r = subprocess.run([*cmd, *files], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
(out / "tail.txt").write_text(r.stdout[-6000:])
rows = []
for c in ET.parse(out / "j.xml").iter("testcase"):
    state = "skip" if c.find("skipped") is not None else "red" if c.find("failure") is not None or c.find("error") is not None else "ok"
    rows.append([c.get("file") or c.get("classname"), c.get("name"), float(c.get("time") or 0), state])
(out / "tests.json").write_text(json.dumps(rows)); (out / "j.xml").unlink()
if how == "cov":
    code = '''
import coverage, gzip, json, os, sys
want = json.load(open("mut/lines.json")); d = coverage.CoverageData(".coverage"); d.read(); ids = {}; got = {}
for f in d.measured_files():
    rel = os.path.relpath(f)
    if rel not in want: continue
    lines = set(want[rel])
    got[rel] = {n: sorted({ids.setdefault(c.split("|")[0], len(ids)) for c in cs if c}) for n, cs in d.contexts_by_lineno(f).items() if n in lines}
json.dump({"ids": list(ids), "got": got}, gzip.open(sys.argv[1], "wt"))
'''
    q = subprocess.run(["uv", "run", "--with", "coverage", "python", "-c", code, str(out / "cov.json.gz")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (out / "audit.txt").write_text("".join(sorted(open("/tmp/audit.txt")))) if os.path.exists("/tmp/audit.txt") else None
    (out / "cov.log").write_text(q.stdout[-3000:])
print(r.stdout[-1500:])
