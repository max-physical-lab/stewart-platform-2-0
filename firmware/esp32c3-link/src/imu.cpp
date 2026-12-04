// The MPU6050 (src/imu.h). Register map: InvenSense MPU-6000/6050 Register Map rev 4.2 (PWR_MGMT_1 0x6B, CONFIG 0x1A, GYRO_CONFIG 0x1B,
// ACCEL_CONFIG 0x1C, ACCEL_XOUT_H 0x3B..GYRO_ZOUT_L 0x48, WHO_AMI 0x75 = 0x68).
#include "imu.h"

#include <Arduino.h>
#include <Wire.h>
#include <esp_timer.h>

static const int PIN_SDA = 0, PIN_SCL = 21;  // (the wiring, 12-04; GPIO21 is also the ROM's boot-log TX: SCL toggles at reset only)
static const uint8_t MPU = 0x68;
static const uint32_t RATE_MAX = 1000;  // samples/s a stream may ask: the accelerometer's own output rate (1 kHz; the gyro's is 1-8 kHz);
                                        // a read is ~0.4 ms at 400 kHz and a ~45-byte line ~0.45 ms of the 1 Mbaud link
static uint32_t rate_hz, next_us;
static uint8_t afs, gfs, dlpf;
static bool awake;
static uint32_t n_samples, n_skipped;  // the stream's samples taken, and the slots it skipped (behind by more than 100 ms: counts)  // woken and its ranges set since the last failure  // the ranges and filter set by `imu cfg` (the sensor's reset values: 0, 0, 0)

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
    awake = put(0x6B, 0x01) && put(0x1A, dlpf) && put(0x1B, (uint8_t)(gfs << 3)) && put(0x1C, (uint8_t)(afs << 3));
    if (awake) delay(30);  // ms: past the gyro clock's start-up and one sample at the slowest filter (dlpf 6: 19 ms delay)
    return awake;
}

static const char *chip(uint8_t who) {  // WHO_AM_I: the register map read here (0x3B..0x48) is the same across this family
    switch (who) {
        case 0x68: return "mpu6050";
        case 0x70: return "mpu6500";
        case 0x71: return "mpu9250";
        case 0x73: return "mpu9255";
        default: return "unknown (mpu6500-family map assumed)";
    }
}

static void sample(char *out, size_t cap) {
    int64_t at = esp_timer_get_time();  // the read's start, µs since boot (64-bit: micros() wraps at 2^32 µs, which is not a whole number of seconds)
    uint8_t b[14];
    int16_t v[7];
    for (int tries = 0;; tries++) {
        if (!awake && !wake()) {
            snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
            return;
        }
        if (get(0x3B, b, 14)) {
            awake = false;
            snprintf(out, cap, "imu none (short read)");
            return;
        }
        bool zero = true;
        for (int i = 0; i < 7; i++) zero &= (v[i] = (int16_t)((b[2 * i] << 8) | b[2 * i + 1])) == 0;
        if (!zero || tries) break;
        awake = false;  // (asleep: woken once more)
    }
    // the stamp: 10 µs units mod 100 s, 7 digits (the longest line is then 60: FW_AUX_TEXT; the host unwraps it: host/machine/realesp.py Heard)
    snprintf(out, cap, "imu %d %d %d %d %d %d %d %07lu", v[0], v[1], v[2], v[4], v[5], v[6], v[3], (unsigned long)(at / 10 % 10000000));
}

void imu_begin() {
    Wire.begin(PIN_SDA, PIN_SCL, 400000);
    Wire.setTimeOut(5);  // ms: a stuck bus costs the link loop at most this
}

void imu_stop() { rate_hz = 0; }

bool imu_command(const char *c, char *out, size_t cap) {
    unsigned long hz, a, g, f;
    if (strcmp(c, "imu") == 0) {
        sample(out, cap);
    } else if (strcmp(c, "imu id") == 0) {
        uint8_t who = 0;
        if (get(0x75, &who, 1)) snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
        else snprintf(out, cap, "imu id 0x%02x %s", who, chip(who));
    } else if (sscanf(c, "imu cfg %lu %lu %lu", &a, &g, &f) == 3) {
        if (a > 3 || g > 3 || f > 6) {
            snprintf(out, cap, "? imu cfg <accel 0-3> <gyro 0-3> <dlpf 0-6>");
        } else {
            afs = (uint8_t)a, gfs = (uint8_t)g, dlpf = (uint8_t)f;
            awake = false;
            if (!wake()) snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
            else snprintf(out, cap, "ok imu accel=%dg gyro=%ddps dlpf=%u", 2 << afs, 250 << gfs, dlpf);
        }
    } else if (sscanf(c, "imu %lu", &hz) == 1) {
        rate_hz = hz > RATE_MAX ? RATE_MAX : hz;
        next_us = micros();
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
    uint32_t period = 1000000UL / rate_hz;
    next_us += period;
    if ((int32_t)(now_us - next_us) > 100000) {  // (behind by a stall, a flash write: no burst to catch up; the slots it skips are counted)
        n_skipped += (now_us - next_us) / period;
        next_us = now_us;
    }
    sample(out, cap);
    n_samples++;
    return true;
}

void imu_counts(uint32_t *samples, uint32_t *skipped) { *samples = n_samples, *skipped = n_skipped; }
