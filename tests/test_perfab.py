"""host/perfab.py sign_ci: the sign test's interval of a median (its order statistics, its coverage)."""

import math

import numpy as np

from host.perfab import sign_ci


def test_the_sign_intervals_order_statistics():
    d = np.arange(10.0)[::-1]
    assert sign_ci(d) == (1.0, 8.0)  # n = 10: d(2), d(9) (two tails 22/1024 ≤ 5 %; d(3), d(8) would be 112/1024)
    assert sign_ci(np.arange(6.0)) == (0.0, 5.0)  # n = 6: the extremes, 2/64
    assert all(math.isnan(x) for x in sign_ci(np.arange(5.0)))  # n = 5: 2/32 > 5 %, no interval


def test_it_covers_the_median_at_least_95_percent():
    rng, n, hit = np.random.default_rng(3), 12, 0
    for _ in range(4000):
        lo, hi = sign_ci(rng.standard_cauchy(n) + 2.0)
        hit += lo <= 2.0 <= hi
    assert hit / 4000 >= 0.95 - 3 * math.sqrt(0.95 * 0.05 / 4000)
