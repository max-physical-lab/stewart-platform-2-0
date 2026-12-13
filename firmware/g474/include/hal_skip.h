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

/* #939 second probe: the wake that fired the skipping event came later than send_at (SKW, 79% of the skips: not timer jitter, not a late send_at). Who armed it, and when? hal_wake_arm is the one arming
 * (called at the end of every handler that runs the core: the tick event, a CAN receive, the main loop's pump). The candidates: the arming came after send_at was already due (a handler ran past it:
 * `at` - send_at > 0, by the due-now path: `due`) or the core asked for a later wake while send_at was still ahead (`at` - send_at < 0, not due). */
enum { SKIP_CTX_THREAD, SKIP_CTX_TICK, SKIP_CTX_OTHER, SKIP_CTXS }; /* the context hal_wake_arm ran in: the main loop, the tick event (TIM2), another interrupt (a CAN receive, USB) */
typedef struct {
    double at;       /* the core's time when the wake that fired this event was armed */
    double prev_end; /* the core's time when the previous tick event ended */
    uint8_t due;     /* that arming took the due-now path (the interrupt pended at once), not a compare */
    uint8_t ctx;     /* SKIP_CTX_* of that arming */
} skip_arm;

typedef struct {
    int32_t arm_gap;  /* us: the compare's target - send_at (> 0: armed for later than the slot was due) */
    int32_t asg_late; /* us: when send_at was set - send_at (> 0: set after it was already due) */
    int32_t asg_lead; /* us: the slot's tick - when send_at was set */
    int32_t arm_late; /* us: when that wake was armed - send_at (> 0: armed after the slot was already due) */
    int32_t prev_end; /* us: when the previous tick event ended - send_at (> 0: it ran past send_at) */
    uint8_t site;
    uint8_t arm_due;
    uint8_t arm_ctx;
} skip_why;

static inline int32_t skip_us(double s) { return (int32_t)(s * 1e6); }

static inline skip_why skip_explain(const skip_send *s, double armed, double send_at, double slot_t, const skip_arm *a) {
    skip_why w = {skip_us(armed - send_at), skip_us(s->at - send_at), skip_us(slot_t - s->at), skip_us(a->at - send_at), skip_us(a->prev_end - send_at), s->site, a->due, a->ctx};
    return w;
}

/* the context of an arming from the IPSR it ran at (0: the main loop) */
static inline uint8_t skip_ctx(uint32_t ipsr, uint32_t tick_ipsr) { return ipsr == 0U ? SKIP_CTX_THREAD : ipsr == tick_ipsr ? SKIP_CTX_TICK : SKIP_CTX_OTHER; }

/* the compare's target in the core's seconds: `now` is the tick event's time, `wake` the TIM2 count it was armed for (read at the event's entry, before the receives re-arm it) */
static inline double skip_armed(double now, uint32_t now_ticks, uint32_t wake, double tick_hz) { return now - (double)(int32_t)(now_ticks - wake) / tick_hz; }
#endif
