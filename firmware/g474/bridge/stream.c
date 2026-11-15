/* Board-timed F5 stream (bench): the host fills a ring with absolute axis targets, a TIM2 compare interrupt (priority 0,
 * above USB) sends one F5 per period on a fixed grid, so the send times do not depend on the host or the USB link.
 *   A <id hex>[,<id hex>...] <period_us> <speed> [<read_div>]
 *                                    configure (stops a running stream, clears the ring and the stats). Up to 3 drives share the
 *                                    bus: <period_us> is each drive's period, the ticks rotate through the ids (period/n apart) and
 *                                    the ring holds the targets in send order (drive 0, 1, 2, 0, ...). read_div m > 0: right after a
 *                                    drive's F5 the board also asks it for 0x31 (every m-th tick; every STAT_EVERY-th such read asks 0x3A
 *                                    instead): the F5, the request and the reply then follow each other on the wire, no collisions.
 *   B <axis> ...                     append targets (signed int24 counts); replies "B <free>"
 *   W                                start on the grid; replies "W <t0_us>" (target k goes out at t0 + k*period/n)
 *   Z                                stop; Y                              report (Y, Y2, YW per bus, YH)
 * The ring running dry holds the last target; after HOLD_US without a new one the board brakes (F7) and stops itself.
 * Stats are the enqueue lateness against the ideal grid (TIM2 us, after the FDCAN TX FIFO write). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bridge.h"
#include "hal_port.h"

#define RING 1024U
#define HOLD_US 100000U
#define HIST 32
#define MAX_IDS 6
#define STAT_EVERY 250U /* per drive: one read in 250 asks the enable state (0x3A) instead of the position */

static volatile int32_t ring[RING];
static volatile uint16_t rhead, rtail;
static volatile bool armed;
static volatile bool tripped, ending, finished;
static uint16_t sids[MAX_IDS], sspeed;
static uint32_t period, tick, rd_div, rd_cnt[MAX_IDS], stat_cnt[MAX_IDS];
static uint8_t nids, jrr;
static int32_t last_axis[MAX_IDS];
static bool have_last;
static bool dar_on;
static uint32_t idle_us, fail_run, fail_seen, prev_tec;

static struct {
    uint32_t n, under, entry_max, min, max, dmax, refused, aborts, tec_max, rec_max, tec_up;
    uint32_t wn[N_BUS], wmin[N_BUS], wmax[N_BUS]; /* wire: SOF-to-SOF interval of consecutive F5s (2 us ticks) */
    uint64_t wsum[N_BUS], wsum2[N_BUS];
    int32_t wprev[N_BUS];
    uint64_t sum, sum2, dsum2;
    uint32_t hist[HIST + 1];
    int32_t prev;
} st;

static void stats_clear(void) {
    memset(&st, 0, sizeof st);
    st.min = 0xFFFFFFFFU;
    st.prev = -1;
    for (int k = 0; k < N_BUS; k++) st.wmin[k] = 0xFFFFFFFFU, st.wprev[k] = -1;
}

static void drain_events(void) {
    for (int k = 0; k < N_BUS; k++) {
        uint16_t ts;
        while (can_tx_event(k, &ts)) {
            if (st.wprev[k] >= 0) {
                uint32_t d = (uint16_t)(ts - (uint16_t)st.wprev[k]);
                st.wn[k]++;
                st.wsum[k] += d;
                st.wsum2[k] += (uint64_t)d * d;
                if (d < st.wmin[k]) st.wmin[k] = d;
                if (d > st.wmax[k]) st.wmax[k] = d;
            }
            st.wprev[k] = ts;
        }
    }
}

static void build(frame *f, uint16_t sid, uint8_t code, const uint8_t *p, uint8_t k) {
    memset(f, 0, sizeof *f);
    f->id = sid;
    f->d[0] = code;
    for (uint8_t i = 0; i < k; i++) f->d[1 + i] = p[i];
    uint8_t sum = (uint8_t)sid;
    for (uint8_t i = 0; i <= k; i++) sum = (uint8_t)(sum + f->d[i]);
    f->d[1 + k] = sum;
    f->n = (uint8_t)(k + 2);
}

void TIM2_IRQHandler(void) {
    if (!(TIM2->SR & TIM_SR_CC1IF)) return;
    TIM2->SR = ~TIM_SR_CC1IF;
    if (!armed) {
        TIM2->DIER &= ~TIM_DIER_CC1IE;
        return;
    }
    uint32_t due = TIM2->CCR1, entry = TIM2->CNT - due;
    TIM2->CCR1 = due + tick;
    uint8_t j = jrr;
    jrr = (uint8_t)((jrr + 1U) % nids);
    bool fresh = rhead != rtail;
    if (fresh) {
        last_axis[j] = ring[rtail];
        rtail = (uint16_t)((rtail + 1U) % RING);
        have_last = true;
        idle_us = 0;
    } else if (ending) { /* every target sent: stand down (no brake: the last target holds) */
        armed = false;
        finished = true;
        return;
    } else {
        st.under++;
        idle_us += tick;
    }
    frame f;
    if (idle_us >= HOLD_US) { /* the host is gone: brake and stand down */
        for (uint8_t i = 0; i < nids; i++) {
            build(&f, sids[i], 0xF7, NULL, 0);
            transmit(&f);
        }
        armed = false;
        tripped = true;
        return;
    }
    uint32_t v = (uint32_t)last_axis[j] & 0xFFFFFFU;
    uint8_t p[6] = {(uint8_t)(sspeed >> 8), (uint8_t)sspeed, 0, (uint8_t)(v >> 16), (uint8_t)(v >> 8), (uint8_t)v};
    build(&f, sids[j], 0xF5, p, 6);
    transmit_marked(&f);
    if (rd_div && ++rd_cnt[j] >= rd_div) { /* the drive answers within ~100 us: F5, request and reply are back to back, a tick later nothing is left on the wire */
        rd_cnt[j] = 0;
        build(&f, sids[j], ++stat_cnt[j] >= STAT_EVERY ? (stat_cnt[j] = 0, 0x3A) : 0x31, NULL, 0);
        transmit(&f);
    }
    uint32_t fails = can_tx_failures();
    if (fails != fail_seen) { /* a full FIFO: nobody takes the frames; after 20 ms give them up (what bridge_hw's can_watch does for single frames) */
        st.refused += fails - fail_seen;
        fail_seen = fails;
        if (++fail_run * tick >= 20000U) {
            can_abort_all();
            st.aborts++;
            fail_run = 0;
        }
    } else fail_run = 0;
    uint32_t ecr = can_ecr(0), tec = ecr & 0xFFU, rec = (ecr >> 8) & 0x7FU; /* the drive's bus: error counters (a collision with a same-id reply shows here) */
    if (tec > st.tec_max) st.tec_max = tec;
    if (rec > st.rec_max) st.rec_max = rec;
    if (tec > prev_tec) st.tec_up++;
    prev_tec = tec;
    drain_events();
    uint32_t lat = TIM2->CNT - due;
    st.n++;
    st.sum += lat;
    st.sum2 += (uint64_t)lat * lat;
    if (lat < st.min) st.min = lat;
    if (lat > st.max) st.max = lat;
    if (entry > st.entry_max) st.entry_max = entry;
    st.hist[lat < HIST ? lat : HIST]++;
    if (st.prev >= 0) {
        int32_t d = (int32_t)lat - st.prev;
        uint32_t ad = (uint32_t)(d < 0 ? -d : d);
        st.dsum2 += (uint64_t)ad * ad;
        if (ad > st.dmax) st.dmax = ad;
    }
    st.prev = (int32_t)lat;
}

static void halt(void) { /* (stream_service restores the retransmission) */
    __disable_irq();
    armed = false;
    TIM2->DIER &= ~TIM_DIER_CC1IE;
    __enable_irq();
}

void stream_arm(const char *p) {
    halt();
    char *e;
    uint16_t ids[MAX_IDS];
    uint8_t n = 0;
    bool ok = true;
    for (;;) { /* "4,5,6": hex ids */
        unsigned long id = strtoul(p, &e, 16);
        if (e == p || !id || id > 0x7FF || n == MAX_IDS) {
            ok = false;
            break;
        }
        ids[n++] = (uint16_t)id;
        p = e;
        if (*p != ',') break;
        p++;
    }
    unsigned long per = strtoul(p, &e, 10), spd = strtoul(e, &e, 10), div = strtoul(e, NULL, 10);
    if (!ok || per < 20U * n || spd > 65535 || div > 1000) {
        out("E bad stream\n");
        return;
    }
    nids = n, jrr = 0;
    for (uint8_t i = 0; i < n; i++) sids[i] = ids[i], rd_cnt[i] = stat_cnt[i] = 0, last_axis[i] = 0;
    period = (uint32_t)per, tick = period / n, sspeed = (uint16_t)spd, rd_div = (uint32_t)div;
    rhead = rtail = 0;
    have_last = tripped = ending = finished = false;
    idle_us = fail_run = 0;
    fail_seen = can_tx_failures();
    stats_clear();
    out("AS %lu %lu\n", per, spd);
}

void stream_push(const char *p) {
    unsigned accepted = 0;
    for (;;) {
        char *e;
        while (*p == ' ') p++;
        if (*p == 'e') { /* end marker: stand down once the ring is empty */
            ending = true;
            break;
        }
        long v = strtol(p, &e, 10);
        if (e == p) break;
        p = e;
        uint16_t next = (uint16_t)((rhead + 1U) % RING);
        if (next == rtail) break;
        ring[rhead] = (int32_t)v;
        __DMB();
        rhead = next;
        accepted++;
    }
    out("B %u %u\n", (unsigned)((rtail + RING - rhead - 1U) % RING), accepted);
}

void stream_go(void) {
    if (!period || rhead == rtail) {
        out("E stream not ready\n");
        return;
    }
    halt();
    for (int k = 0; k < N_BUS; k++) for (uint16_t ts; can_tx_event(k, &ts);) {} /* a previous run's last event is not this run's first */
    for (int k = 0; k < N_BUS; k++) st.wprev[k] = -1;
    uint64_t t0 = now_us() + 3000U; /* reported in the same 64-bit time the F lines carry */
    TIM2->CCR1 = (uint32_t)t0;
    TIM2->SR = ~TIM_SR_CC1IF;
    HAL_NVIC_SetPriority(TIM2_IRQn, 0U, 0);
    HAL_NVIC_EnableIRQ(TIM2_IRQn);
    /* the F5s are idempotent (the next tick carries a newer target): a collision with the drive's same-id reply drops one instead of
     * both nodes repeating it until the error counters separate them (16 failures, TEC 134, 1.4 ms) */
    if (!rd_div) { /* with reads (several drives, replies on the bus) a frame that loses arbitration to another drive's reply must be repeated, not dropped */
        can_retransmit(false);
        dar_on = true;
    }
    armed = true;
    TIM2->DIER |= TIM_DIER_CC1IE;
    char ts[21];
    u64s(ts, t0);
    out("W %s\n", ts);
}

void stream_stop(void) {
    halt();
    out("Z\n");
}

void stream_report(void) {
    __disable_irq();
    typeof(st) c = st;
    bool run = armed, trip = tripped, fin = finished;
    unsigned fill = (rhead + RING - rtail) % RING;
    __enable_irq();
    out("Y %d %d %d %lu %lu %lu %lu %lu %lu\n", run, trip, fin, (unsigned long)c.n, (unsigned long)c.under, (unsigned long)c.min,
        (unsigned long)c.max, (unsigned long)c.entry_max, (unsigned long)c.dmax);
    out("Y2 %lu %lu %lu %lu %lu %u %lu %lu\n", (unsigned long)(c.sum >> 32), (unsigned long)c.sum, (unsigned long)(c.sum2 >> 32),
        (unsigned long)c.sum2, (unsigned long)c.dsum2, fill, (unsigned long)c.refused, (unsigned long)c.aborts);
    out("YE %lu %lu %lu\n", (unsigned long)c.tec_max, (unsigned long)c.rec_max, (unsigned long)c.tec_up);
    for (int k = 0; k < N_BUS; k++)
        if (c.wn[k]) out("YW b%d %lu %lu %lu %lu %lu %lu %lu\n", k + 1, (unsigned long)c.wn[k], (unsigned long)(c.wsum[k] >> 32), (unsigned long)c.wsum[k],
                         (unsigned long)(c.wsum2[k] >> 32), (unsigned long)c.wsum2[k], (unsigned long)c.wmin[k], (unsigned long)c.wmax[k]);
    char h[HIST * 6 + 8];
    int n = 0;
    for (int i = 0; i <= HIST; i++) n += sprintf(h + n, " %lu", (unsigned long)c.hist[i]);
    out("YH%s\n", h);
}

bool stream_active(void) { return armed; }

void stream_service(void) {
    if (dar_on && !armed) {
        can_retransmit(true);
        dar_on = false;
    }
}

bool stream_hold(uint64_t now) { /* host frames (reads) go out only between ticks: 300 us after one, 300 us before the next */
    if (!armed) return false;
    uint32_t since = (uint32_t)now - (TIM2->CCR1 - tick), busy = rd_div ? 700U : 300U, guard = rd_div ? 400U : 300U; /* after a tick: the F5 and the read's request and reply */
    return since < busy || since + guard > tick;
}
