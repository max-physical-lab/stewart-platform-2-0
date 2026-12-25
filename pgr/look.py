import sys, numpy as np
f, k = sys.argv[1], sys.argv[2]
z = np.load(f)[k]
print("t  along  off | v true | est v | bias | tilt along deg")
for c in z.T[::max(1, z.shape[1] // 400)]:
    if -0.31 <= c[0] <= 0.42: print(f"{c[0]:6.2f} {c[1]:7.1f} {c[2]:6.1f} | {c[3]:6.1f} | {c[5]:6.1f} | {c[6]:6.0f} | {c[7]:5.2f}")
