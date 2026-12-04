// The MPU6050 on the ESP32-C3's I2C (SDA GPIO21, SCL GPIO0; address 0x68, AD0 low): commands `imu`, `imu <hz>`, `imu cfg`, `imu id`,
// `i2c scan` (src/main.cpp lists them), and its stream of samples to the link.
#pragma once
#include <stddef.h>
#include <stdint.h>

void imu_begin();
// a command for the IMU or the I2C bus: true if it was one (its answer in out, cap bytes)
bool imu_command(const char *c, char *out, size_t cap);
// the stream's next sample into out when one is due (imu <hz>): true if out holds a line to send
bool imu_poll(uint32_t now_us, char *out, size_t cap);
void imu_stop();
void imu_counts(uint32_t *samples, uint32_t *skipped);  // the stream's samples taken since boot, and the slots it skipped
