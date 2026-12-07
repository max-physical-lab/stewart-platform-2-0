/* The ESP's fan words, driven from text (tests/test_fan_parity.py holds host/emu/espwire.py to them): each stdin line is `<ms> <command>`; the answer
 * (or `-` when the command is not a fan command) is printed one per line. Plain C99, built with the same flags as the test. */
#include <stdio.h>
#include <stdlib.h>

#include "../src/fanline.h"

int main(void) {
    fan_state f = {0};
    char in[128], out[64];
    while (fgets(in, sizeof in, stdin)) {
        in[strcspn(in, "\r\n")] = 0;
        char *sp = strchr(in, ' ');
        if (!sp) continue;
        *sp = 0;
        puts(fan_line(&f, sp + 1, (uint32_t)strtoul(in, NULL, 10), out, sizeof out) ? out : "-");
    }
    return 0;
}
