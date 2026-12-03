/* Host test of firmware/common/nmea_line.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "nmea_line.h"

static int feed(nmea_rx *r, const char *s) {
    int got = 0;
    for (; *s; s++) got += nmea_feed(r, *s);
    return got;
}

int main(void) {
    char line[80];
    size_t n = nmea_format(line, sizeof line, "ESP,7,1234");
    assert(n == strlen(line) && strcmp(line + n - 2, "\r\n") == 0);
    nmea_rx r = {0};
    assert(feed(&r, line) == 1 && strcmp(r.buf, "ESP,7,1234") == 0 && r.good == 1 && r.bad == 0);
    /* a known NMEA sentence: the checksum is the standard one */
    assert(feed(&r, "$GPGLL,5300.97914,N,00259.98174,E,125926,A*28\n") == 1);
    /* wrong checksum */
    char badl[80];
    strcpy(badl, line);
    badl[n - 3] = badl[n - 3] == '0' ? '1' : '0';
    assert(feed(&r, badl) == 0 && r.bad == 1);
    /* overlong: dropped, and the next line still parses */
    char longl[200] = "$";
    memset(longl + 1, 'A', 150);
    strcpy(longl + 151, "*00\r\n");
    assert(feed(&r, longl) == 0 && r.bad == 2);
    assert(feed(&r, line) == 1);
    /* a line cut short by a new `$`: bad, the new one good; noise before `$` ignored */
    assert(feed(&r, "$ESP,1,2*") == 0);
    assert(feed(&r, line) == 1 && r.bad == 3);
    assert(feed(&r, "garbage\n\r") == 0 && feed(&r, line) == 1);
    /* LF only (no CR) */
    line[n - 2] = '\n', line[n - 1] = 0;
    assert(feed(&r, line) == 1);
    printf("nmea_line: ok (%u good, %u bad)\n", r.good, r.bad);
    return 0;
}
