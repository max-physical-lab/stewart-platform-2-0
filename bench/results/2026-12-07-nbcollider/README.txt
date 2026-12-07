tools/colliderproof.py, seed 7, 100 000 poses (box1.3 / box0.7 / box0.4 / wall, 25 000 each).
old = coal at 679201858 (verdicts -n 100000 --workers 4), new = compiled queries (nbmesh + nbobb).
compare.json: accept/reject and the rejecting pair agree on every pose; nominal minimum distances differ by at most 1.2e-13 mm.
tables.json: every pair of the clearance tables' placements, within / contact queries against coal: 0 disagreements, distances to 5.6e-14.
tick/: a throwaway script (800 Hz tick lateness of an emu hub, 20 s idle then 60 s with a planner walk running back to back); tick-mem-old-N = coal and
processes, tick-mem-collider-N = threads (N=1,3 on a quiet machine; 4,5 and sw-* beside other sessions' jobs, runs 2/5-old are contaminated);
sw-<interval>-N = the new tree at a Python switch interval of that many seconds.
footprint/: a throwaway script (vmmap phys_footprint of every process of an emu hub: warmed, after a Go plan, after a routine compile);
main-stages-*: another (what the hub's main process holds, stage by stage in a fresh process).
