"""This repo's own sources as data: the modules a file imports (closure.py) and
numba's on-disk cache keyed to them (jitcache.py). Neutral: every package
(space, balance, design, tests) may import it; it imports none of them.
Importing it starts recording the source each repo module is compiled from
(imported.py): kernels are keyed by what this process runs, not by the disk."""

from . import imported  # noqa: F401 — installs the recorder
