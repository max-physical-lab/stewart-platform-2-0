import json, math, sys
from pathlib import Path
import rv
def P(name, n, lean, first=600, **k):
    out = []
    for s in range(first, first + n):
        a = s * 2.4; out += rv.pair(name, [s], level=[lean * math.cos(a), lean * math.sin(a)], **k)
    return out
R5, R6 = "tennis:roll_s=2.93e-3", "tennis:roll_s=3.52e-3"
S = {
 "a": lambda: P("lean1.8 tennis", 24, 1.8, truth="tennis") + P("lean1.8 brk5", 24, 1.8, truth=R5) + P("lean1.8 brk6", 24, 1.8, truth=R6),
 "b": lambda: P("lean3.5 tennis", 24, 3.5, truth="tennis") + P("lean3.5 golf", 16, 3.5, host="golf", truth="golf") + P("lean3.5 rand", 24, 3.5, truth=None),
 "c": lambda: P("lean3.5 brk6", 16, 3.5, truth=R6) + P("lean6 tennis", 16, 6., truth="tennis") + P("dent 3deg", 16, 1.0, truth="tennis", dent=[.052, 10.]) + P("dent 6deg", 16, 1.0, truth="tennis", dent=[.105, 10.]),
}
if __name__ == "__main__":
    js = S[sys.argv[1]]()
    for j in js:
        if j.get("truth", 0) is None: j["truth"] = f"rand:{j['seed']}"
    rv.main(js, sys.argv[2], 4); rv.table(json.loads(Path(sys.argv[2]).read_text()))
