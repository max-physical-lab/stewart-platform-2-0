import sys
F = sys.argv[1] + "/control/kfkernel.py"; s = open(F).read()
if "noise" in sys.argv[2]:
    a = "            m[NOISE] += s.adapt * (min(sample, NOISE_CLIP * max(m[NOISE], least)) - m[NOISE])\n"; assert a in s
    s = s.replace(a, "            m[NOISE] = max(least, m[NOISE] * (1 + s.adapt if sample > 0.6931 * m[NOISE] else 1 - s.adapt))\n")
if "third" in sys.argv[2]:
    old = s[s.index("    dx, dy, was = z0 - x[0], z1 - x[1], m[ODD]"):s.index("@numba.njit(cache=True)\ndef holds")]
    s = s.replace(old, '''    dx, dy, was = z0 - x[0], z1 - x[1], m[ODD]
    lim = ODD_SD * ODD_SD
    if dx * dx + dy * dy <= lim * ((P[0, 0] + P[1, 1]) / 2 + R):
        m[ODD] = 0.0
        return False
    m[ODD] = was + 1.0
    if was < 2.0:
        return True
    n = int(m[COUNT])
    b, a = Z[(n - 2) % FRAMES], Z[(n - 3) % FRAMES]
    dt, d0 = t - a[0], b[0] - a[0]
    ux, uy, w = (z0 - a[1]) / dt, (z1 - a[2]) / dt, d0 / dt
    ex, ey = b[1] - a[1] - ux * d0, b[2] - a[2] - uy * d0
    if ex * ex + ey * ey <= lim * R * (1 + w * w + (1 - w) * (1 - w)):
        _rolls(x, P, m, (z0, z1, ux, uy, 0.0, 4), R, math.sqrt(2 * R) / dt)
        m[ODD] = 0.0
    return True


''')
open(F, "w").write(s)
