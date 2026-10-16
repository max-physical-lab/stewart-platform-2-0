"""匯流排/同步/自動回報實驗：PYTHONPATH=. uv run python -u -m bench.gaps <port> <out_dir> [scenario ...]"""
from __future__ import annotations

import sys

from . import tests6 as G
from .protection import main

SCENARIOS = [
    ("service", G.service),
    ("autoreport", G.autoreport),
    ("sync", G.sync),
    ("reach", G.reach),
    ("timed_f6", G.timed_f6),
    ("reach_stuck", G.reach_stuck),
    ("autoreport_load", G.autoreport_load),
    ("rebase", G.rebase),
]

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:], SCENARIOS)
