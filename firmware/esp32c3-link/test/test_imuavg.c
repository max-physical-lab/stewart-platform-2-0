/* Host test of firmware/esp32c3-link/src/imuavg.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <stdio.h>
#include <string.h>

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
    /* the text that goes out (`win.none_line` when bad, as imu_poll sends): one failed read at every position of the window,
       at window sizes 3, 5 and 7, fills exactly at avg_n reads and sends that failure's line -- the last position is the one a
       capture after the full check missed (it sent the previous window's line, or an empty one) */
    static const char *const ERR_A = "imu none (short read)";
    static const char *const ERR_B = "imu none (no ack at 0x68)";
    const int16_t good[IMUAVG_WORDS] = {1, 2, 3, 4, 5, 6, 7};
    imuwin_t win;
    for (uint32_t n = 3; n <= 7; n += 2) {
        for (uint32_t pos = 0; pos < n; pos++) {
            imuwin_reset(&win);
            for (uint32_t k = 0; k < n; k++)
                assert(imuwin_read(&win, k == pos ? NULL : good, 1000 * (int64_t)k, n, k == pos ? ERR_A : NULL) == (k == n - 1));
            assert(win.bad && win.acc.n == n - 1 && strcmp(win.none_line, ERR_A) == 0);
        }
    }
    /* a window of failed reads fills only at its avg_n-th read (one `imu none` line at the window's rate, not one a read) */
    imuwin_reset(&win);
    for (int k = 0; k < 5; k++) assert(imuwin_read(&win, NULL, 1000 * k, 5, ERR_A) == (k == 4));
    assert(win.bad && win.acc.n == 0 && strcmp(win.none_line, ERR_A) == 0);
    /* two failures with different lines: the first failure's line goes out */
    imuwin_reset(&win);
    for (int k = 0; k < 5; k++)
        assert(imuwin_read(&win, k == 1 || k == 3 ? NULL : good, 1000 * k, 5, k == 1 ? ERR_B : k == 3 ? ERR_A : NULL) == (k == 4));
    assert(win.bad && strcmp(win.none_line, ERR_B) == 0);
    /* two windows in a row with different errors: each sends its own line, none carries over (each completed here by its first failure) */
    imuwin_reset(&win);
    for (int k = 0; k < 5; k++) assert(imuwin_read(&win, k == 4 ? NULL : good, 1000 * k, 5, k == 4 ? ERR_A : NULL) == (k == 4));
    assert(strcmp(win.none_line, ERR_A) == 0);
    imuwin_reset(&win);
    for (int k = 0; k < 5; k++) assert(imuwin_read(&win, k == 4 ? NULL : good, 1000 * k, 5, k == 4 ? ERR_B : NULL) == (k == 4));
    assert(strcmp(win.none_line, ERR_B) == 0);
    /* a clean window fills at its avg_n-th read and means the good reads */
    imuwin_reset(&win);
    for (int k = 0; k < 5; k++) assert(imuwin_read(&win, (int16_t[]){10, 20, 30, 40, 50, 60, 70}, 1000 * k, 5, NULL) == (k == 4));
    assert(!win.bad && win.none_line[0] == 0);
    imuavg_mean(&win.acc, m);
    assert(m[0] == 10 && m[6] == 70 && imuavg_stamp_us(&win.acc) == 2000);
    imuwin_reset(&win);
    assert(!imuwin_read(&win, NULL, 9000, 5, ERR_A) && win.bad && win.n == 1);
    puts("test_imuavg ok");
    return 0;
}
