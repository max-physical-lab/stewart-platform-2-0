/* #939 (what a skipped slot is made of), the two timings the HAL_PROF image adds to each skip record (hal_prof.c): why the slot's dispatch came only that late.
 * A dispatch runs only in the tick event (hal_tick_event: the TIM2 compare; the CAN receives before it only move bus.free), so "the timer or a bus event" is asked of
 * the compare: was it armed for this slot's send_at (arm_gap <= 0: it was due then) or for something later (the compare was armed before send_at was set, or for another
 * term)? And of send_at: was it set in time (asg_late = 0) or only after it was due (the first dispatch is late by construction, however punctual the timer)?
 * No HAL here, so the host's unit tests (firmware/g474/test/ut_probe.c) run the same arithmetic. */
#ifndef HAL_SKIP_H
#define HAL_SKIP_H
#include <stdint.h>

enum { SKIP_SITE_SLOT, SKIP_SITE_LOCK, SKIP_SITE_PUSH, SKIP_SITES }; /* where a leg's send_at was set: slot() after a slot, lock() the first slot, fw_dispatch behind a reply window */

typedef struct {
    double at;    /* the core's time when send_at was last set */
    uint8_t site; /* SKIP_SITE_* */
} skip_send;

typedef struct {
    int32_t arm_gap;  /* us: the compare's target - send_at (> 0: armed for later than the slot was due) */
    int32_t asg_late; /* us: when send_at was set - send_at (> 0: set after it was already due) */
    int32_t asg_lead; /* us: the slot's tick - when send_at was set */
    uint8_t site;
} skip_why;

static inline int32_t skip_us(double s) { return (int32_t)(s * 1e6); }

static inline skip_why skip_explain(const skip_send *s, double armed, double send_at, double slot_t) {
    skip_why w = {skip_us(armed - send_at), skip_us(s->at - send_at), skip_us(slot_t - s->at), s->site};
    return w;
}

/* the compare's target in the core's seconds: `now` is the tick event's time, `wake` the TIM2 count it was armed for (read at the event's entry, before the receives re-arm it) */
static inline double skip_armed(double now, uint32_t now_ticks, uint32_t wake, double tick_hz) { return now - (double)(int32_t)(now_ticks - wake) / tick_hz; }
#endif
