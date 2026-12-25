// The IMU stream's oversample average (`imu avg <n>`, src/imu.cpp): n reads of the seven words are summed and one line goes out with their
// mean, stamped at the middle of the window's read starts. Plain C so a host test checks the arithmetic (make -C firmware/esp32c3-link test).
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define IMUAVG_WORDS 7  // ax ay az temp gx gy gz, as the sensor lays them (registers 0x3B..0x48)

typedef struct {
    int32_t sum[IMUAVG_WORDS];  // n <= 16: 16 * 32768 fits
    uint32_t n;
    int64_t first_us, last_us;  // the first and the last read's start
} imuavg_t;

static inline void imuavg_reset(imuavg_t *a) {
    for (int i = 0; i < IMUAVG_WORDS; i++) a->sum[i] = 0;
    a->n = 0;
}

static inline void imuavg_add(imuavg_t *a, const int16_t v[IMUAVG_WORDS], int64_t at_us) {
    for (int i = 0; i < IMUAVG_WORDS; i++) a->sum[i] += v[i];
    if (a->n == 0) a->first_us = at_us;
    a->last_us = at_us;
    a->n++;
}

// the mean of what was added, rounded to the nearest count (halves away from zero)
static inline void imuavg_mean(const imuavg_t *a, int16_t out[IMUAVG_WORDS]) {
    int32_t n = (int32_t)a->n, h = n / 2;
    for (int i = 0; i < IMUAVG_WORDS; i++) out[i] = (int16_t)((a->sum[i] >= 0 ? a->sum[i] + h : a->sum[i] - h) / n);
}

// the window's time: the middle of the first and the last read's start (a boxcar's centre)
static inline int64_t imuavg_stamp_us(const imuavg_t *a) { return (a->first_us + a->last_us) / 2; }

// one line's window: avg_n reads, a failed one among them counting toward the window (its line goes at the window's rate, not the read's)
typedef struct {
    imuavg_t acc;         // the good reads
    uint32_t n;           // reads of the window so far, failed ones included
    bool bad;             // a read of the window failed: the line is `imu none`, not the mean
    char none_line[32];   // the first failed read's line (the longest: `imu none (no ack at 0x68)`)
} imuwin_t;

static inline void imuwin_reset(imuwin_t *w) {
    imuavg_reset(&w->acc);
    w->n = 0;
    w->bad = false;
    w->none_line[0] = 0;
}

// one read of the window (`v` NULL: the read failed, `fail_line` its line); true when the window is full.
// The first failure's line is kept before the window is judged full, so a window that failure completes sends it.
static inline bool imuwin_read(imuwin_t *w, const int16_t v[IMUAVG_WORDS], int64_t at_us, uint32_t avg_n, const char *fail_line) {
    if (v) imuavg_add(&w->acc, v, at_us);
    else {
        if (!w->bad) snprintf(w->none_line, sizeof w->none_line, "%s", fail_line ? fail_line : "");
        w->bad = true;
    }
    return ++w->n >= avg_n;
}
