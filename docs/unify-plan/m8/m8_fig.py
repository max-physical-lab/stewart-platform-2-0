import json, sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
S, OUT = sys.argv[1], sys.argv[2]
R = json.load(open(S + "/m8_rows.json"))
src = np.array([r["src"] for r in R]); run = np.array([r["run"] for r in R])
v = np.array([r["v"] for r in R]); A = np.array([r["amp"] for r in R]); res = np.array([r["res"] for r in R])
X = np.column_stack([v, A])
def fit(m):
    return np.linalg.lstsq(X[m], res[m], rcond=None)[0]
allm = np.ones(len(R), bool)
b = fit(allm)
print("final (v, A) model: c_v %.5f deg/(deg/s), c_A %.5f deg/deg" % tuple(b))
# grouped 10-fold CV by run
runs = np.unique(run); rng = np.random.default_rng(0); rng.shuffle(runs); errs = []
for f in np.array_split(runs, 10):
    te = np.isin(run, f); errs.append(res[te] - X[te] @ fit(~te))
e = np.concatenate(errs)
print("CV (10-fold by run): RMSE %.3f deg, p95 |err| %.3f deg (n %d)" % (np.sqrt(np.mean(e ** 2)), np.percentile(np.abs(e), 95), len(e)))
hi = v > 230
b_lo = fit(~hi); e_hi = res[hi] - X[hi] @ b_lo
print("holdout v>230 (train v<=200, n %d): RMSE %.3f deg, bias %+.3f deg" % (hi.sum(), np.sqrt(np.mean(e_hi ** 2)), np.mean(e_hi)))
wb = src == "W-B"
b_nb = fit(~wb); e_wb = res[wb] - X[wb] @ b_nb
print("holdout W-B single-leg (train without W-B, n %d): RMSE %.3f deg, bias %+.3f deg" % (wb.sum(), np.sqrt(np.mean(e_wb ** 2)), np.mean(e_wb)))
json.dump({"c": b.tolist(), "cv_rmse": float(np.sqrt(np.mean(e ** 2))), "holdout_hi_rmse": float(np.sqrt(np.mean(e_hi ** 2))),
           "holdout_hi_bias": float(np.mean(e_hi)), "holdout_wb_rmse": float(np.sqrt(np.mean(e_wb ** 2))), "holdout_wb_bias": float(np.mean(e_wb))},
          open(S + "/m8_final.json", "w"), indent=1)
fig, ax = plt.subplots(1, 2, figsize=(10.5, 4.4))
col = {"W-A": "tab:gray", "W-C": "tab:blue", "W-B": "tab:purple"}
for s_ in ("W-A", "W-C", "W-B"):
    m = src == s_
    ax[0].scatter(v[m], res[m], s=10, color=col[s_], alpha=0.5, label=s_)
vv = np.linspace(0, 260, 50)
for Aa, ls in ((25, "--"), (50, "-")):
    ax[0].plot(vv, b[0] * vv + b[1] * Aa, "k" + ls, lw=1, label=f"model, A={Aa}°")
ax[0].set(xlabel="leg's peak command speed v, deg/s", ylabel="lag-aligned error of the leg, deg", title="residual per leg (lag removed)")
ax[0].legend(fontsize=7)
B = json.load(open(S + "/m8_budget.json"))
vs = sorted(int(k) for k in B)
def band(key):
    med = [np.median(B[str(x)][key]) for x in vs]; lo = [np.percentile(B[str(x)][key], 5) for x in vs]; hi_ = [np.percentile(B[str(x)][key], 95) for x in vs]
    return np.array(med), np.array(lo), np.array(hi_)
for key, lab, c_ in (("total", "uncompensated (lag + residual)", "tab:red"), ("res", "lag-compensated (residual)", "tab:green")):
    med, lo, hi_ = band(key)
    ax[1].plot(vs, med, "o-", color=c_, label=lab)
    ax[1].fill_between(vs, lo, hi_, color=c_, alpha=0.15)
ax[1].axhline(1.5, color="k", ls="--", lw=1, label="ERR e = 1.5 mm")
ax[1].set(xlabel="speed, deg/s (peak, the roundtrip's own geometry)", ylabel="ERR metric of the error budget, mm",
          title="the error budget against ERR (median, p5–p95)")
ax[1].legend(fontsize=7)
fig.suptitle("M8: per-leg residual model (W-A, W-B, W-C) and its budget in ERR's metric", fontsize=9)
fig.tight_layout(); fig.savefig(OUT, dpi=130); print("fig", OUT)
