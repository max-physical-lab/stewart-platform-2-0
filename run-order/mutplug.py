"""pytest plugin: one fault (env FAULT) put into a module as it is imported; the checkout itself is not touched."""

import os
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

from faults import FAULTS

ROOT = Path(__file__).resolve().parents[1]
if fault := os.environ.get("FAULT"):
    file, old, new = FAULTS[fault][:3]
    target = str(ROOT / file)
    text = Path(target).read_text()
    assert text.count(old) == 1, (fault, text.count(old))
    assert file[:-3].replace("/", ".") not in sys.modules
    get_code = SourceFileLoader.get_code

    def faulty(self, name):
        if os.path.abspath(self.path) != target:
            return get_code(self, name)
        print(f"FAULT {fault} in {file}", file=sys.__stderr__, flush=True)
        return compile(text.replace(old, new), target, "exec")

    SourceFileLoader.get_code = faulty
