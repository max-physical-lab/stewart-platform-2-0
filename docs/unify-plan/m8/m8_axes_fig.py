import json, sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
S, OUT = sys.argv[1], sys.argv[2]
O = json.load(open(S + "/m8_off.json")); MAP = json.load(open(S + "/wc_map.json"))
SL = {"x+": 6.1, "y+": 7.7, "z+": 6.6, "pitch+": 6.5, "yaw+": 5.5, "roll+": 6.3}
fig, ax = plt.subplots(1, 2, figsize=(10.5, 4.2))
axes = list(SL)
for k, a in enumerate(axes):
    e = [o["e_off"] for o in O if o["src"] == "wc" and o["speed"] == 250 and MAP.get(o["run"], {}).get("axis") == a]
    ax[0].scatter([k] * len(e), e, color="tab:red", s=18)
    ax[0].hlines(SL[a], k - 0.3, k + 0.3, color="k", lw=1.2)
ax[0].set_xticks(range(len(axes))); ax[0].set_xticklabels(axes)
ax[0].set(ylabel="off-path error, ERR metric (mm)", title="250 deg/s: measured per run (dots) vs local slack (bars)")
for sp, col in ((150, "tab:blue"), (200, "tab:orange"), (250, "tab:red")):
    g = [o for o in O if o["speed"] == sp]
    ax[1].scatter([o["vmax"] for o in g], [o["e_off"] for o in g], color=col, s=14, label=f"{sp} (speed of the run)")
ax[1].set(xlabel="leg's peak command speed, deg/s", ylabel="off-path error (mm)", title="off-path error vs speed (all runs)")
ax[1].legend(fontsize=7)
fig.suptitle("M8 v2: the off-path error the certificate needs (per run, errslack's definition: one common delay)", fontsize=9)
fig.tight_layout(); fig.savefig(OUT, dpi=130); print("fig", OUT)
