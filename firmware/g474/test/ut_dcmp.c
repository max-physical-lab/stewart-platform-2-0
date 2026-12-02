/* firmware/g474/src/hal_dcmp.c (the target's double comparisons on integer bits) against the C compiler's own operators, for every pair of a spread of
 * values: specials (NaN, +-inf, +-0, subnormals, the extremes) and random bit patterns. */
#include <stdint.h>
#include <string.h>

#include "../src/hal_dcmp.c"
#include "ut.h"

static uint64_t bits(double x) {
    uint64_t u;
    memcpy(&u, &x, sizeof u);
    return u;
}

void ut_dcmp(void) {
    double v[] = {0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1e-310, -1e-310, 4.9e-324, -4.9e-324, 1.7976931348623157e308, -1.7976931348623157e308, 2.2250738585072014e-308,
                  1.0 + 2.220446049250313e-16, 1e9, -1e9, 12345.678, -12345.678, 1.0 / 0.0, -1.0 / 0.0, 0.0 / 0.0, -(0.0 / 0.0)};
    int n = (int)(sizeof v / sizeof v[0]), bad = 0;
    uint32_t r = 7U;
    double w[64];
    int m = 0;
    for (int i = 0; i < n; i++) w[m++] = v[i];
    for (; m < 64; m++) {
        uint64_t u = 0;
        for (int k = 0; k < 4; k++) { r = r * 1664525U + 1013904223U; u = u << 16 | (r >> 12 & 0xFFFFU); }
        memcpy(&w[m], &u, sizeof u);
    }
    for (int i = 0; i < m; i++)
        for (int j = 0; j < m; j++) {
            double a = w[i], b = w[j];
            uint64_t x = bits(a), y = bits(b);
            bad += (__wrap___aeabi_dcmplt(x, y) != 0) != (a < b);
            bad += (__wrap___aeabi_dcmple(x, y) != 0) != (a <= b);
            bad += (__wrap___aeabi_dcmpgt(x, y) != 0) != (a > b);
            bad += (__wrap___aeabi_dcmpge(x, y) != 0) != (a >= b);
            bad += (__wrap___aeabi_dcmpeq(x, y) != 0) != (a == b);
        }
    CHECK(bad == 0);
}
