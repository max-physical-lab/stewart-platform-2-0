/* The command dispatch of the ESP32-C3 link (src/main.cpp's command()): the head commands answered before the IMU and OTA
 * commands are offered the line, and the tail commands answered after they decline it. Plain C99 (no Arduino): host-tested
 * by firmware/esp32c3-link/test/test_linkcmd.c. The device code owns the answers' effects (the baud change, the reboot);
 * this header owns only which command a line is and the value it carries. */
#ifndef LINKCMD_H
#define LINKCMD_H

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "nmea_line.h"

typedef enum { LINKCMD_HEAD_NONE = 0, LINKCMD_PING, LINKCMD_STATUS } linkcmd_head_t;
typedef enum {
    LINKCMD_UNKNOWN = 0,
    LINKCMD_COUNTS,
    LINKCMD_REBOOT,
    LINKCMD_RATE,
    LINKCMD_PAD,
    LINKCMD_BAUD,
    LINKCMD_BAUD_USB_ONLY
} linkcmd_tail_t;

/* the commands answered before `imu …` / `ota …` / `info` are offered the line */
static inline linkcmd_head_t linkcmd_head(const char *c) {
    if (strcmp(c, "ping") == 0) return LINKCMD_PING;
    if (strcmp(c, "status") == 0) return LINKCMD_STATUS;
    return LINKCMD_HEAD_NONE;
}

/* the commands answered after they decline the line; on RATE/PAD/BAUD, *v carries the value the line named */
static inline linkcmd_tail_t linkcmd_tail(const char *c, bool from_link, unsigned long *v) {
    unsigned long n;
    if (strcmp(c, "counts") == 0) return LINKCMD_COUNTS;
    if (strcmp(c, "reboot") == 0) return LINKCMD_REBOOT;
    if (sscanf(c, "rate %lu", &n) == 1) return *v = n, LINKCMD_RATE;
    if (sscanf(c, "pad %lu", &n) == 1) return *v = n, LINKCMD_PAD;
    if (sscanf(c, "baud %lu", &n) == 1 && n >= 1200) return *v = n, from_link ? LINKCMD_BAUD_USB_ONLY : LINKCMD_BAUD;
    return LINKCMD_UNKNOWN;
}

/* a heartbeat's filler count fits one line */
static inline unsigned long linkcmd_pad_clamp(unsigned long v) { return v > NMEA_MAX ? NMEA_MAX : v; }

#endif
