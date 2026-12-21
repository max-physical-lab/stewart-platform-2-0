/* Host test of firmware/esp32c3-link/src/linkcmd.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>

#include "../src/linkcmd.h"

int main(void) {
    unsigned long v = 0;

    /* the head: answered before the IMU/OTA commands are offered the line */
    assert(linkcmd_head("ping") == LINKCMD_PING);
    assert(linkcmd_head("status") == LINKCMD_STATUS);
    assert(linkcmd_head("") == LINKCMD_HEAD_NONE);
    assert(linkcmd_head("ping ") == LINKCMD_HEAD_NONE);
    assert(linkcmd_head("Ping") == LINKCMD_HEAD_NONE);
    assert(linkcmd_head("statusx") == LINKCMD_HEAD_NONE);
    assert(linkcmd_head("ota status") == LINKCMD_HEAD_NONE);  /* the OTA command, not this one */
    assert(linkcmd_head("counts") == LINKCMD_HEAD_NONE);
    assert(linkcmd_head("imu") == LINKCMD_HEAD_NONE);
    assert(linkcmd_head("info") == LINKCMD_HEAD_NONE);

    /* the tail: exact commands */
    assert(linkcmd_tail("counts", false, &v) == LINKCMD_COUNTS);
    assert(linkcmd_tail("counts", true, &v) == LINKCMD_COUNTS);
    assert(linkcmd_tail("reboot", false, &v) == LINKCMD_REBOOT);
    assert(linkcmd_tail("reboot", true, &v) == LINKCMD_REBOOT);
    assert(linkcmd_tail("counts ", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("reboot now", false, &v) == LINKCMD_UNKNOWN);

    /* rate: the value it carried; 0 is back to back. A missing value is unknown, not a rate */
    assert(linkcmd_tail("rate 50", false, &v) == LINKCMD_RATE && v == 50);
    assert(linkcmd_tail("rate 0", false, &v) == LINKCMD_RATE && v == 0);
    assert(linkcmd_tail("rate 1000", true, &v) == LINKCMD_RATE && v == 1000);
    assert(linkcmd_tail("rate 10x", false, &v) == LINKCMD_RATE && v == 10);  /* trailing junk ignored (pinned) */
    assert(linkcmd_tail("rate50", false, &v) == LINKCMD_RATE && v == 50);    /* no space needed (pinned) */
    assert(linkcmd_tail("rate -1", false, &v) == LINKCMD_RATE);              /* %lu takes the sign (pinned, value is the platform's) */
    assert(linkcmd_tail("rate", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("rate ", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("rate x", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("rates 50", false, &v) == LINKCMD_UNKNOWN);

    /* pad: carried raw here, clamped on use to what fits a line */
    assert(linkcmd_tail("pad 0", false, &v) == LINKCMD_PAD && v == 0);
    assert(linkcmd_tail("pad 65", false, &v) == LINKCMD_PAD && v == 65);
    assert(linkcmd_tail("pad", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("pad x", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_pad_clamp(0) == 0);
    assert(linkcmd_pad_clamp(NMEA_MAX - 1) == (unsigned long)(NMEA_MAX - 1));
    assert(linkcmd_pad_clamp(NMEA_MAX) == (unsigned long)NMEA_MAX);
    assert(linkcmd_pad_clamp(NMEA_MAX + 1) == (unsigned long)NMEA_MAX);
    assert(linkcmd_pad_clamp(ULONG_MAX) == (unsigned long)NMEA_MAX);

    /* baud: at least 1200, and USB only. Below 1200 is unknown from either side, never the USB-only answer */
    assert(linkcmd_tail("baud 1200", false, &v) == LINKCMD_BAUD && v == 1200);
    assert(linkcmd_tail("baud 1000000", false, &v) == LINKCMD_BAUD && v == 1000000);
    assert(linkcmd_tail("baud 9600x", false, &v) == LINKCMD_BAUD && v == 9600);
    assert(linkcmd_tail("baud 115200", true, &v) == LINKCMD_BAUD_USB_ONLY && v == 115200);
    assert(linkcmd_tail("baud 1199", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("baud 1199", true, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("baud 0", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("baud", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("baud x", true, &v) == LINKCMD_UNKNOWN);

    /* everything else: unknown here (the head, IMU and OTA commands never reach the tail when they claim the line) */
    assert(linkcmd_tail("ping", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("status", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("imu 100", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("imu rate xyz", false, &v) == LINKCMD_UNKNOWN);  /* a declined IMU command falls through to `?` */
    assert(linkcmd_tail("ota end", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("info", false, &v) == LINKCMD_UNKNOWN);
    assert(linkcmd_tail("", false, &v) == LINKCMD_UNKNOWN);
    puts("linkcmd: ok");
    return 0;
}
