Cross-branch semantic resolutions only (the coordinator's rule). Each patch is applied as its own visible commit
("merge-train fixup <id>") right after its step's merge, and carries a one-line reason here.

- 3.patch: step 3 (lane-d-p24c) keeps the step-2 side of host/legs/gap.py and tests/test_tapestat.py. The shadow windows
  (tapestat.window_stat, DEG) come from the m0f union, which is step 5; they arrive with step 5, not step 3.
