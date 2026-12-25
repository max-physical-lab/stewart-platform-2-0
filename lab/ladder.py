"""LAB. The table (lab/fast.py `table`) of runs kept in files: python lab/ladder.py LABEL=FILE[,FILE…] …"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lab.fast import table
res = []
for a in sys.argv[1:]:
    label, _, files = a.partition("=")
    for f in files.split(","):
        res += [json.loads(l) | {"law": label} for l in open(f) if l.strip()]
print(table(res))
