/* The fault text: which legs, and the causes added to it (host/fwpower.py's messages). */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"

void fw_legs_str(char *out, size_t n, unsigned mask) {
    size_t k = 0;
    out[k++] = '[';
    for (int i = 0; i < FW_N && k + 4 < n; i++)
        if (mask >> i & 1) k += (size_t)snprintf(out + k, n - k, k > 1 ? ", %d" : "%d", i);
    snprintf(out + k, n - k, "]");
}

void fw_say(fw_t *f, const char *why) { /* add a cause to the fault, once each (a dead drive's misses refire) */
    if (!f->has_fault) {
        snprintf(f->fault, sizeof f->fault, "%s", why);
        f->has_fault = true;
    } else if (!strstr(f->fault, why)) {
        size_t n = strlen(f->fault);
        snprintf(f->fault + n, sizeof f->fault - n, "; %s", why);
    }
}
