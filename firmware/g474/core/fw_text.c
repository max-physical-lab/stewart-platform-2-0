/* The fault text: which legs, and the causes added to it. */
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

/* drop the oldest cause of the fault that is not about an ambiguous leg (the one the host acts on: it needs the cause to name the leg's q_ref); false: nothing left to drop */
static bool drop_oldest(char *fault) {
    char *c = fault;
    while (c) {
        char *end = strstr(c, "; ");
        size_t n = end ? (size_t)(end - c) : strlen(c);
        if (!(n >= 9 && strstr(c, "ambiguous") && strstr(c, "ambiguous") < c + n)) {
            if (end) memmove(c, end + 2, strlen(end + 2) + 1);
            else if (c == fault) fault[0] = 0;
            else c[-2] = 0; /* the last cause: its separator goes with it */
            return true;
        }
        c = end ? end + 2 : NULL;
    }
    return false;
}

/* add a cause to the fault, once each (a dead drive's misses refire). The text holds FW_FAULT_LEN: a cause that does not fit makes room by dropping the
 * oldest ones. The text is for people: the host names the ambiguous legs from the HEALTH tail (wire rev 3, fw_app.c), so a cut cause costs no leg
 * its turn. (Until 12-11 night the full text dropped the newest; six legs' "no reply" filled it and the "leg N ambiguous" after them never showed.) */
void fw_say(fw_t *f, const char *why) {
    if (!f->has_fault) {
        snprintf(f->fault, sizeof f->fault, "%s", why);
        f->has_fault = true;
        return;
    }
    if (strstr(f->fault, why)) return;
    size_t w = strlen(why);
    while (strlen(f->fault) + 2 + w + 1 > sizeof f->fault && f->fault[0] && drop_oldest(f->fault)) {}
    size_t n = strlen(f->fault);
    if (n) snprintf(f->fault + n, sizeof f->fault - n, "; %s", why);
    else snprintf(f->fault, sizeof f->fault, "%s", why);
}
