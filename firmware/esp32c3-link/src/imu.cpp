// The MPU6050 (src/imu.h). Register map: InvenSense MPU-6000/6050 Register Map rev 4.2 (PWR_MGMT_1 0x6B, CONFIG 0x1A, GYRO_CONFIG 0x1B,
// ACCEL_CONFIG 0x1C, ACCEL_XOUT_H 0x3B..GYRO_ZOUT_L 0x48, WHO_AMI 0x75 = 0x68).
#include "imu.h"

#include "imuavg.h"

#include <Arduino.h>
#include <Wire.h>
#include <esp_timer.h>

static const int PIN_SDA = 0, PIN_SCL = 21;  // (the wiring, 12-04; GPIO21 is also the ROM's boot-log TX: SCL toggles at reset only)
static const uint8_t MPU = 0x68;
static const uint32_t AVG_MAX = 16;  // reads a line may average (imuavg.h: the sum fits int32 to 65536)
static const uint32_t RATE_MAX = 1000;  // samples/s a stream may ask: the accelerometer's own output rate (1 kHz; the gyro's is 1-8 kHz);
                                        // a read is ~0.4 ms at 400 kHz and a ~45-byte line ~0.45 ms of the 1 Mbaud link
static uint32_t rate_hz, next_us;
static uint8_t afs, gfs, dlpf, adlpf;  // the ranges and filter set by `imu cfg` (the sensor's reset values: 0, 0, 0); adlpf: the accelerometer's own filter (A_DLPF_CFG, register 0x1D; its reset value 0 = 460 Hz)
static bool adlpf_set;  // `imu cfg` gave it: only then is 0x1D written (the MPU-6050 has no such register)
static const uint8_t AVG_DEFAULT = 5;  // reads averaged into a line unless `imu avg` says otherwise (user 12-12: 200 lines/s of 1 kHz reads; REAL A/B: the 50-100 Hz noise falls 30 %)
static uint8_t avg_n = AVG_DEFAULT;  // `imu avg <n>`: reads averaged into one line (1: every read is a line)
static imuwin_t win;
static char none_line[32];  // the window's first failed read's `imu none` line: sent when the window fills (imuwin_read)
static bool awake;  // woken and its ranges set since the last failure
static uint32_t n_samples, n_skipped;  // the stream's samples taken, and the slots it skipped (behind by more than 100 ms: counts)

static bool put(uint8_t reg, uint8_t v) {
    Wire.beginTransmission(MPU);
    Wire.write(reg);
    Wire.write(v);
    return Wire.endTransmission() == 0;
}

static int get(uint8_t reg, uint8_t *b, uint8_t n) {  // 0, or an error word
    Wire.beginTransmission(MPU);
    Wire.write(reg);
    if (Wire.endTransmission(false) != 0) return 1;
    if (Wire.requestFrom(MPU, n) != n) return 2;
    for (uint8_t i = 0; i < n; i++) b[i] = (uint8_t)Wire.read();
    return 0;
}

// awake with the ranges asked, then a wait for its first sample (bench 2026-12-04: read at once, all seven words were 0). A power-cycle of
// the sensor alone puts it back asleep at its defaults: a sample of all zeros (temperature included) wakes it again
static bool wake() {
    awake = put(0x6B, 0x01) && put(0x1A, dlpf) && put(0x1B, (uint8_t)(gfs << 3)) && put(0x1C, (uint8_t)(afs << 3)) && (!adlpf_set || put(0x1D, adlpf));
    if (awake) delay(30);  // ms: past the gyro clock's start-up and one sample at the slowest filter (dlpf 6: 19 ms delay)
    return awake;
}

static const char *chip(uint8_t who) {  // WHO_AM_I: the register map read here (0x3B..0x48) is the same across this family
    switch (who) {
        case 0x68: return "mpu6050";
        case 0x70: return "mpu6500";
        case 0x72: return "mpu6500-family";  // the bench's module (12-04): registers 0x3B..0x48 as the 6500's
        case 0x71: return "mpu9250";
        case 0x73: return "mpu9255";
        default: return "unknown (mpu6500-family map assumed)";
    }
}

// one read of the seven words (wakes the sensor when it needs it): true with v and the read's start `at`, else out holds the `imu none` line
static bool read7(int16_t v[7], int64_t *at, char *out, size_t cap) {
    *at = esp_timer_get_time();  // the read's start, µs since boot (64-bit: micros() wraps at 2^32 µs, which is not a whole number of seconds)
    uint8_t b[14];
    for (int tries = 0;; tries++) {
        if (!awake && !wake()) {
            snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
            return false;
        }
        if (get(0x3B, b, 14)) {
            awake = false;
            snprintf(out, cap, "imu none (short read)");
            return false;
        }
        bool zero = true;
        for (int i = 0; i < 7; i++) zero &= (v[i] = (int16_t)((b[2 * i] << 8) | b[2 * i + 1])) == 0;
        if (!zero || tries) return true;
        awake = false;  // (asleep: woken once more)
    }
}

// the line: the stamp is 10 µs units mod 100 s, 7 digits (the longest line is then 60: FW_AUX_TEXT; the host unwraps it: host/machine/espaux.py Heard)
static void format(const int16_t v[7], int64_t at, char *out, size_t cap) {
    snprintf(out, cap, "imu %d %d %d %d %d %d %d %07lu", v[0], v[1], v[2], v[4], v[5], v[6], v[3], (unsigned long)(at / 10 % 10000000));
}

static void sample(char *out, size_t cap) {
    int16_t v[7];
    int64_t at;
    if (read7(v, &at, out, cap)) format(v, at, out, cap);
}

void imu_begin() {
    Wire.begin(PIN_SDA, PIN_SCL, 400000);
    Wire.setTimeOut(5);  // ms: a stuck bus costs the link loop at most this
}

void imu_stop() {
    rate_hz = 0;
    avg_n = AVG_DEFAULT;  // (a stream's property: the next one starts from the default)
    imuwin_reset(&win);
}

bool imu_command(const char *c, char *out, size_t cap) {
    unsigned long hz, a, g, f, af, n;
    if (strcmp(c, "imu") == 0) {
        sample(out, cap);
    } else if (strncmp(c, "imu rate ", 9) == 0) {
        const char *query = c + 9;
        if (strlen(query) != 8 || strspn(query, "0123456789abcdef") != 8) return false;
        snprintf(out, cap, "ok imu rate=%lu query=%s", (unsigned long)rate_hz, query);
    } else if (strcmp(c, "imu id") == 0) {
        uint8_t who = 0;
        if (get(0x75, &who, 1)) snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
        else snprintf(out, cap, "imu id 0x%02x %s", who, chip(who));
    } else if (strncmp(c, "imu cfg ", 8) == 0) {
        int k = sscanf(c, "imu cfg %lu %lu %lu %lu", &a, &g, &f, &af);
        if (k < 3 || a > 3 || g > 3 || f > 6 || (k == 4 && af > 7)) {
            snprintf(out, cap, "? imu cfg <accel 0-3> <gyro 0-3> <dlpf 0-6> [<accel dlpf 0-7>]");
        } else {
            afs = (uint8_t)a, gfs = (uint8_t)g, dlpf = (uint8_t)f;
            if (k == 4) adlpf = (uint8_t)af, adlpf_set = true;
            awake = false;
            if (!wake()) snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
            else if (adlpf_set) snprintf(out, cap, "ok imu accel=%dg gyro=%ddps dlpf=%u adlpf=%u", 2 << afs, 250 << gfs, dlpf, adlpf);
            else snprintf(out, cap, "ok imu accel=%dg gyro=%ddps dlpf=%u", 2 << afs, 250 << gfs, dlpf);
        }
    } else if (sscanf(c, "imu avg %lu", &n) == 1) {
        if (n < 1 || n > AVG_MAX || rate_hz * n > RATE_MAX) {
            snprintf(out, cap, "? imu avg <1-%u> (rate x avg at most %lu reads/s)", (unsigned)AVG_MAX, (unsigned long)RATE_MAX);
        } else {
            avg_n = (uint8_t)n;
            imuwin_reset(&win);
            snprintf(out, cap, "ok imu avg=%lu", n);
        }
    } else if (sscanf(c, "imu %lu", &hz) == 1) {
        uint32_t most = RATE_MAX / avg_n;  // (the reads a second are rate x avg)
        rate_hz = hz > most ? most : hz;
        next_us = micros();
        imuwin_reset(&win);
        snprintf(out, cap, "ok imu rate=%lu", (unsigned long)rate_hz);
    } else if (strcmp(c, "i2c scan") == 0) {
        int n = snprintf(out, cap, "i2c");
        for (uint8_t a7 = 0x08; a7 < 0x78 && n > 0 && (size_t)n + 4 < cap; a7++) {
            Wire.beginTransmission(a7);
            if (Wire.endTransmission() == 0) n += snprintf(out + n, cap - n, " %02x", a7);
        }
        if (n == 3) snprintf(out, cap, "i2c none");
    } else {
        return false;
    }
    return true;
}

bool imu_poll(uint32_t now_us, char *out, size_t cap) {
    if (!rate_hz || (int32_t)(now_us - next_us) < 0) return false;
    uint32_t period = 1000000UL / (rate_hz * avg_n);
    next_us += period;
    if ((int32_t)(now_us - next_us) > 100000) {  // (behind by a stall, a flash write: no burst to catch up; the slots it skips are counted)
        n_skipped += (now_us - next_us) / period;
        next_us = now_us;
        imuwin_reset(&win);  // (a window across the stall is not a window)
    }
    n_samples++;
    if (avg_n == 1) {
        sample(out, cap);
        return true;
    }
    int16_t v[7];
    int64_t at;
    bool ok = read7(v, &at, out, cap);  // (a failed read counts toward the window: its `imu none` line goes at the window's rate, not the read's)
    if (!ok && !win.bad) snprintf(none_line, sizeof none_line, "%s", out);  // (the window's first failure: its line is the one sent when the window fills, this read included)
    if (imuwin_read(&win, ok ? v : NULL, at, avg_n)) {
        if (win.bad) snprintf(out, cap, "%s", none_line);
        else {
            imuavg_mean(&win.acc, v);
            format(v, imuavg_stamp_us(&win.acc), out, cap);
        }
        imuwin_reset(&win);
        return true;
    }
    return false;
}

void imu_counts(uint32_t *samples, uint32_t *skipped) { *samples = n_samples, *skipped = n_skipped; }
