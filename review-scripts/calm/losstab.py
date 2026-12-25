"""python losstab.py FILE...: by case and host, over all runs"""
import json, sys
import numpy as np
rows = [json.loads(l) for p in sys.argv[1:] for l in open(p)]
print(f"{'streams':34s}{'host':10s}{'sway deg: mean, worst s':>26s}{'not kept':>10s}{'settle s':>10s}{'farthest':>10s}{'rail':>7s}{'unread':>8s}")
for loss in dict.fromkeys(r["loss"] for r in rows):
    for how in dict.fromkeys(r["how"] for r in rows):
        q = [r for r in rows if r["loss"] == loss and r["how"] == how]
        if not q:
            continue
        h, s, p = ([r for r in q if r["case"] == c] for c in ("hold", "steps", "push"))
        sec = np.array([r["sec"] for r in h])
        ends = [e for r in s for e in r["ends"]]
        st = [x if x is not None else 4.0 for r in s for x in r["settles"]]
        far = [r["far"] for r in s + p]
        print(f"{loss:34s}{how:10s}{np.sqrt((sec**2).mean()):16.2f}{sec.max():10.2f}{sum(e > 10 for e in ends):5d}/{len(ends):<4d}{np.median(st):10.2f}{max(far):10.0f}{sum(r['rail'] for r in p) + sum(r['far'] >= 120 for r in s):4d}/{len(p) + len(s):<3d}{np.mean([r['unposed'] for r in q]):7.0f}")
