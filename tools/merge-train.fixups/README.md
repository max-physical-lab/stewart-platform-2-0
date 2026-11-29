Cross-branch semantic resolutions only (the coordinator's rule). Each patch is applied as its own visible commit
("merge-train fixup <id>") right after its step's merge, and carries a one-line reason here.

- 3.patch: step 3 (lane-d-p24c) keeps the step-2 side of host/legs/gap.py and tests/test_tapestat.py. The shadow windows
  (tapestat.window_stat, DEG) come from the m0f union, which is step 5; they arrive with step 5, not step 3.
- 4.patch: step 4 (lane-e-p210) keeps both sides' rows: host/verbtable.py (the cal next and calrun step.run rows and lane E's skip.watch), tests/test_verbs.py (cal next in the policy expectations). Hand-resolved in run 2; the parity test is the arbiter.
- 5.patch: step 5 (m0f-p51-real) takes its side of host/legs/gap.py and tests/test_tapestat.py: the shadow windows (tapestat.window_stat, DEG) arrive here, not at step 3.
- 6.patch: step 6 (lane C) tests/test_verbs.py: the lane-P5.1 side (ladder.status rows) plus cal next. The verb table is the same as step 5's.

How a step with a fixup resolves: a hand conflict in a file takes ours by default, then the patch applies as its own commit
("merge-train fixup <id>"). A fixup already in place (rerere replayed the same resolution) is skipped.
