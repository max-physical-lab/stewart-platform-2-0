tools/colliderproof.py, seed 7, 100 000 poses (box1.3 / box0.7 / box0.4 / wall, 25 000 each).
old = coal at 679201858 (verdicts -n 100000 --workers 4), new = compiled queries (nbmesh + nbobb).
compare.json: accept/reject and the rejecting pair agree on every pose; nominal minimum distances differ by at most 1.2e-13 mm.
tables.json: every pair of the clearance tables' placements, within / contact queries against coal: 0 disagreements, distances to 5.6e-14.
