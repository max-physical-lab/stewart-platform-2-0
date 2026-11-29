Cross-branch semantic fixups only. A fixup is a patch on top of a step's merge, applied as its own visible commit
("merge-train fixup <id>") by tools/merge-train-fixup.sh. It applies to the step's base or the train stops with "fixup <id> stale"
and the conflicting hunks; nothing is merged over a stale fixup. Regenerating one is a deliberate, visible act.

Only rerere-recorded resolutions and fixups apply by themselves. An unrecorded conflict stops the train (a person resolves it,
and the commit records the resolution for rerere).

- 3.patch: step 3 (lane-d-p24c) keeps the step-2 side of host/legs/gap.py and tests/test_tapestat.py. The shadow windows
  (tapestat.window_stat, DEG) come from the m0f union, which is step 5; they arrive with step 5, not step 3.

Removed: 4, 5, 6 (the hand resolutions of run 2 and 3). They are resolutions of conflicts, so they belong in rerere's cache,
recorded by the commit that resolves them, not in this directory. The default-to-ours behaviour is gone with them.
