/* Host test of firmware/esp32c3-link/src/imuavg.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <stdio.h>

#include "../src/imuavg.h"

static void add(imuavg_t *a, int16_t x, int64_t at) {
    int16_t v[IMUAVG_WORDS];
    for (int i = 0; i < IMUAVG_WORDS; i++) v[i] = (int16_t)(x * (i + 1));
    imuavg_add(a, v, at);
}

int main(void) {
    imuavg_t a;
    int16_t m[IMUAVG_WORDS];
    /* the mean of a ramp, each word scaled by its index; the stamp the middle of the first and the last start */
    imuavg_reset(&a);
    for (int k = 0; k < 5; k++) add(&a, (int16_t)(10 + k), 1000000 + 1000 * k);
    imuavg_mean(&a, m);
    for (int i = 0; i < IMUAVG_WORDS; i++) assert(m[i] == 12 * (i + 1));
    assert(a.n == 5 && imuavg_stamp_us(&a) == 1002000);
    /* rounding to the nearest count, halves away from zero, both signs: (1+2)/2 = 1.5 -> 2, (-1-2)/2 -> -2, (1+1+2)/3 = 1.33 -> 1 */
    imuavg_reset(&a);
    add(&a, 1, 0), add(&a, 2, 1000);
    imuavg_mean(&a, m);
    assert(m[0] == 2);
    imuavg_reset(&a);
    add(&a, -1, 0), add(&a, -2, 1000);
    imuavg_mean(&a, m);
    assert(m[0] == -2);
    imuavg_reset(&a);
    add(&a, 1, 0), add(&a, 1, 1000), add(&a, 2, 2000);
    imuavg_mean(&a, m);
    assert(m[0] == 1);
    /* the full-scale words: 16 reads at the int16 limits do not overflow the sum, the mean is exact */
    imuavg_reset(&a);
    for (int k = 0; k < 16; k++) {
        int16_t v[IMUAVG_WORDS] = {32767, -32768, 32767, -32768, 32767, -32768, 32767};
        imuavg_add(&a, v, 0);
    }
    imuavg_mean(&a, m);
    assert(m[0] == 32767 && m[1] == -32768 && m[6] == 32767);
    /* a reset starts a new window: the first start is the new one's */
    imuavg_reset(&a);
    add(&a, 3, 5000);
    assert(a.n == 1 && imuavg_stamp_us(&a) == 5000);
    puts("test_imuavg ok");
    return 0;
}
