/* Host test of firmware/esp32c3-link/src/fanline.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../src/fanline.h"

static const char *say(fan_state *f, const char *c, uint32_t now) {
    static char out[64];
    assert(fan_line(f, c, now, out, sizeof out));
    return out;
}

int main(void) {
    fan_state f = {0};
    int pm = -1;
    /* parsing */
    assert(fan_parse("fan", &pm) == 0 && fan_parse("fan 250", &pm) == 1 && pm == 250 && fan_parse("fan 0", &pm) == 1 && pm == 0);
    assert(fan_parse("fan 1000", &pm) == 1 && pm == 1000);
    assert(fan_parse("fan 1001", &pm) == -2 && fan_parse("fan -1", &pm) == -2 && fan_parse("fan x", &pm) == -2 && fan_parse("fan 5 6", &pm) == -2);
    assert(fan_parse("fan ", &pm) == -2 && fan_parse("fans", &pm) == -1 && fan_parse("imu", &pm) == -1);
    char out[64];
    assert(!fan_line(&f, "imu", 0, out, sizeof out));
    /* off at the start; a query says so */
    assert(strcmp(say(&f, "fan", 5), "fan pm=0 duty=0 kick=0") == 0);
    /* a target under the kick level, from off: the kick runs a second, then the target */
    assert(strcmp(say(&f, "fan 130", 100), "fan pm=130 duty=160 kick=1") == 0);
    assert(strcmp(say(&f, "fan", 1099), "fan pm=130 duty=160 kick=1") == 0);
    assert(strcmp(say(&f, "fan", 1100), "fan pm=130 duty=130 kick=0") == 0);
    /* a change while running: no kick */
    assert(strcmp(say(&f, "fan 120", 2000), "fan pm=120 duty=120 kick=0") == 0);
    /* a target at or over the kick level, from off: no kick */
    assert(strcmp(say(&f, "fan 0", 3000), "fan pm=0 duty=0 kick=0") == 0);
    assert(strcmp(say(&f, "fan 160", 3001), "fan pm=160 duty=160 kick=0") == 0);
    /* off in the middle of a kick ends it */
    assert(strcmp(say(&f, "fan 0", 4000), "fan pm=0 duty=0 kick=0") == 0);
    assert(strcmp(say(&f, "fan 110", 4001), "fan pm=110 duty=160 kick=1") == 0);
    assert(strcmp(say(&f, "fan 0", 4500), "fan pm=0 duty=0 kick=0") == 0);
    /* a bad value changes nothing and says how it is asked */
    assert(strcmp(say(&f, "fan 2000", 4600), "? fan <pm 0-1000>") == 0 && f.pm == 0);
    /* the ms clock wraps: a kick begun just before 2^32 ends after it */
    fan_state w = {0};
    assert(strcmp(say(&w, "fan 120", 0xFFFFFF00U), "fan pm=120 duty=160 kick=1") == 0);
    assert(strcmp(say(&w, "fan", 0xFFFFFFFFU), "fan pm=120 duty=160 kick=1") == 0);
    assert(strcmp(say(&w, "fan", 0xFFFFFF00U + FAN_KICK_MS), "fan pm=120 duty=120 kick=0") == 0);
    puts("fanline: ok");
    return 0;
}
