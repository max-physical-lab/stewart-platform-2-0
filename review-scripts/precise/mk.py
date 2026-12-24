import json, os
d = os.path.dirname(os.path.abspath(__file__)) + "/"
off = {"roll_max": 0, "answer_max": 0}; none = {"near": 1e9, "join": 1e9}
V = {"today": {**off, "ctl": none}, "none": {"ctl": none}, "near5": {}, "near3": {"ctl": {"near": 3.0}}, "near8": {"ctl": {"near": 8.0}}}
def job(n, **k): json.dump(k, open(d + n + ".json", "w"))
T = {"truths": ["tennis"], "seeds": [0, 1, 2]}; R = {"truths": ["rand"]}
job("f_a", tests=["F6", "F8", "F12"], variants=V, **T)
job("f_b", tests=["F10", "F14"], variants=V, truths=["tennis"], seeds=[0, 1, 2, 3])
job("f_c", tests=["F4", "F6"], variants={k: V[k] for k in ("near5", "near8")}, seeds=list(range(10)), **R)
job("f_d", tests=["F8", "F10"], variants={k: V[k] for k in ("today", "none", "near5")}, seeds=list(range(8)), **R)
