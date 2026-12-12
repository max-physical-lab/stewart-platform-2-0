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

/* "legs [a, b]: tail" -> the tail (from the ':') and the legs' mask; NULL: a cause of another form */
static const char *legs_cause(const char *s, unsigned *mask) {
    if (strncmp(s, "legs [", 6)) return NULL;
    *mask = 0;
    for (s += 6; *s >= '0' && *s < '0' + FW_N;) {
        *mask |= 1u << (*s++ - '0');
        if (s[0] == ',' && s[1] == ' ') s += 2;
    }
    return s[0] == ']' && s[1] == ':' ? s + 1 : NULL;
}

/* take out the cause at `c` (up to `end`, its "; " or NULL for the last) */
static void cut_cause(char *fault, char *c, char *end) {
    if (end) memmove(c, end + 2, strlen(end + 2) + 1);
    else if (c == fault) fault[0] = 0;
    else c[-2] = 0; /* the last cause: its separator goes with it */
}

/* Legs that fail for one reason are one cause, not one each (six legs' "no reply" filled the text and the last leg never showed): the standing cause
 * with `why`'s tail is taken out and `why`'s legs take its in. `merged` gets the new words; false: nothing to merge with. */
static bool merge_legs(char *fault, const char *why, char *merged, size_t n) {
    unsigned mine, theirs;
    const char *tail = legs_cause(why, &mine);
    if (!tail) return false;
    for (char *c = fault, *end; c; c = end ? end + 2 : NULL) {
        end = strstr(c, "; ");
        const char *t = legs_cause(c, &theirs);
        size_t len = strlen(tail);
        if (!t || (end ? (size_t)(end - t) : strlen(t)) != len || strncmp(t, tail, len)) continue;
        char l[24];
        fw_legs_str(l, sizeof l, mine | theirs);
        snprintf(merged, n, "legs %s%s", l, tail);
        cut_cause(fault, c, end);
        return true;
    }
    return false;
}

/* drop the oldest cause of the fault that is not about an ambiguous leg (the one the host acts on: it needs the cause to name the leg's q_ref); false: nothing left to drop */
static bool drop_oldest(char *fault) {
    char *c = fault;
    while (c) {
        char *end = strstr(c, "; ");
        size_t n = end ? (size_t)(end - c) : strlen(c);
        if (!(n >= 9 && strstr(c, "ambiguous") && strstr(c, "ambiguous") < c + n)) {
            cut_cause(fault, c, end);
            return true;
        }
        c = end ? end + 2 : NULL;
    }
    return false;
}

/* add a cause to the fault, once each (a dead drive's misses refire), legs of one reason merged into one (merge_legs). The text holds FW_FAULT_LEN: a cause that does not fit makes room by dropping the
 * oldest ones. The text is for people: the host names the ambiguous legs from the HEALTH tail (wire rev 3, fw_app.c), so a cut cause costs no leg
 * its turn. (Until 12-11 night the full text dropped the newest; six legs' "no reply" filled it and the "leg N ambiguous" after them never showed.) */
void fw_say(fw_t *f, const char *why) {
    if (!f->has_fault) {
        snprintf(f->fault, sizeof f->fault, "%s", why);
        f->has_fault = true;
        return;
    }
    if (strstr(f->fault, why)) return;
    char merged[FW_FAULT_LEN];
    if (merge_legs(f->fault, why, merged, sizeof merged)) why = merged;
    size_t w = strlen(why);
    while (strlen(f->fault) + 2 + w + 1 > sizeof f->fault && f->fault[0] && drop_oldest(f->fault)) {}
    size_t n = strlen(f->fault);
    if (n) snprintf(f->fault + n, sizeof f->fault - n, "; %s", why);
    else snprintf(f->fault, sizeof f->fault, "%s", why);
}
