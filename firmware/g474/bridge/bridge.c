/* G474 CAN <-> USB-CDC transparent bridge (pio env `bridge`): the ESP32 firmware/can-bridge's line protocol, so
 * bench/bridge.py and the bench tools drive it unchanged (plus the IMU's M/I lines, imu.c). It knows frames and timestamps, not the drives' protocol;
 * the hardware (every frame on every bus that is up) is bridge_hw.c. Time is the board's microseconds.
 *   host -> bridge: T <id> <data> | Q <id> <data> (wait for the id's reply, 150 ms) | P <id> <data> <period_us> <n> | S | R
 *                   | A/B/W/Z/Y (G474: board-timed F5 stream, stream.c) | U (G474 only: into the ROM's USB DFU, to flash without the BOOT0 jumper)
 *                   | G (pin scan, 300 ms: G <pin> activity|low lines, then G done)
 *   bridge -> host: F <id> <data> <t_us> | K <t_us> <data> | X <t_us> <n> | D | S <state> <tec> <rec> 0 0 0 0 b<bus> | E <msg>
 * No watchdog and no core: a bench tool (the controller firmware is src/main.c). */
#include <stdlib.h>
#include <string.h>

#include "bridge.h"

#define EXPIRE_US 150000 /* a request with no reply for this long is dropped (the ESP32 bridge's kExpireUs) */
#define QUIET_US 3000    /* then the bus must be quiet this long before the next frame */

/* ---- the ESP32 bridge's pacing: nothing goes out while a request is unanswered ---- */
static frame txq[8], poll_f;
static bool txq_expect[8];
static uint8_t txq_head, txq_n;
static uint32_t poll_period, poll_left, wait_id;
static uint64_t poll_next, wait_since, drain_until;
static int outstanding;

static void read_bus(void) {
    frame f;
    for (int k = 0; k < N_BUS; k++) {
        while (can_rx(k, &f)) {
            uint64_t t = now_us();
            if (drain_until && t + QUIET_US > drain_until) drain_until = t + QUIET_US;
            if (outstanding && f.id == wait_id) {
                outstanding--;
                wait_since = t;
            }
            char h[17];
            hex(h, f.d, f.n);
            char ts[21];
            u64s(ts, t);
            out("F %x %s %s\n", f.id, h, ts);
        }
    }
    can_watch();
}

static void expect_reply(uint16_t id, uint64_t t) {
    outstanding++;
    wait_id = id;
    wait_since = t;
}

static void schedule(void) {
    uint64_t t = now_us();
    if (stream_hold(t)) return;
    if (outstanding) {
        if (t - wait_since < EXPIRE_US) return;
        char ts[21];
        u64s(ts, t);
        out("X %s %d\n", ts, outstanding);
        outstanding = 0;
        drain_until = t + QUIET_US;
    }
    if (drain_until) {
        if (t < drain_until) return;
        drain_until = 0;
    }
    if (txq_n) {
        frame *f = &txq[txq_head];
        bool expect = txq_expect[txq_head];
        txq_head = (txq_head + 1) % 8;
        txq_n--;
        if (transmit(f)) {
            if (expect) expect_reply(f->id, now_us());
            char h[17];
            hex(h, f->d, f->n); /* the echo: the host pairs timestamps by content, a dropped frame does not shift them */
            char ts[21];
            u64s(ts, now_us());
            out("K %s %s\n", ts, h);
        }
        return;
    }
    if (poll_left && t >= poll_next) {
        if (transmit(&poll_f)) expect_reply(poll_f.id, t);
        poll_next += poll_period;
        if (poll_next < t) poll_next = t + poll_period; /* behind: realign, no catch-up */
        if (--poll_left == 0) out("D\n");
    }
}

/* ---- commands ---- */
static int nib(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    c |= 0x20;
    return (c >= 'a' && c <= 'f') ? c - 'a' + 10 : -1;
}

static const char *parse_frame(const char *p, frame *f) { /* "<id> <data>": the rest, or NULL */
    while (*p == ' ') p++;
    char *end;
    unsigned long id = strtoul(p, &end, 16);
    if (end == p || id > 0x7FF) return NULL;
    p = end;
    while (*p == ' ') p++;
    memset(f, 0, sizeof *f);
    f->id = (uint16_t)id;
    while (*p && *p != ' ') {
        int hi = nib(p[0]), lo = p[1] ? nib(p[1]) : -1;
        if (hi < 0 || lo < 0 || f->n == 8) return NULL;
        f->d[f->n++] = (uint8_t)(hi << 4 | lo);
        p += 2;
    }
    return p;
}

static void enqueue(const char *p, bool expect) {
    frame f;
    if (!parse_frame(p, &f)) {
        out("E bad frame\n");
        return;
    }
    if (txq_n == 8) {
        out("E tx queue full\n");
        return;
    }
    uint8_t slot = (txq_head + txq_n++) % 8;
    txq[slot] = f;
    txq_expect[slot] = expect;
}

static void start_poll(const char *p) {
    p = parse_frame(p, &poll_f);
    if (!p) {
        out("E bad frame\n");
        return;
    }
    char *end;
    poll_period = strtoul(p, &end, 10);
    poll_left = strtoul(end, NULL, 10);
    poll_next = now_us();
}

static void handle(char *line) {
    switch (line[0] | 0x20) {
    case 't': enqueue(line + 1, false); break;
    case 'q': enqueue(line + 1, true); break;
    case 'p': start_poll(line + 1); break;
    case 's': can_status(); break;
    case 'r':
        can_recover();
        out("K recovery\n");
        break;
    case 'g': pin_scan(); break;
    case 'f': fan_pwm(atoi(line + 1)); out("PWM %d%%\n", atoi(line + 1)); break;
    case 'h': out("H %lu\n", (unsigned long)fan_tach_hz()); break;
    case 'k': fan_tach_hist(); break;
    case 'i': imu_scan(); break;
    case 'x': fan_response(atoi(line + 1)); break;
    case 'd': fan_pullcheck(); break;
    case 'o': pin_pullup_search(); break;
    case 'a': stream_arm(line + 1); break;
    case 'b': stream_push(line + 1); break;
    case 'z': stream_stop(); break;
    case 'y': stream_report(); break;
    case 'w': stream_go(); break;
    case 'u': enter_dfu(); break;
    default: out("E unknown\n");
    }
}

static void read_usb(void) {
    static char buf[160];
    static size_t n;
    int c;
    while ((c = usb_getc()) >= 0) {
        if (c == '\r') continue;
        if (c == '\n') {
            buf[n] = 0;
            if (n) handle(buf);
            n = 0;
        } else if (n < sizeof buf - 1) buf[n++] = (char)c;
    }
}

int main(void) {
    hw_init();
    imu_init();
    uint64_t blink = 0;
    for (;;) {
        read_usb();
        read_bus();
        schedule();
        stream_service();
        if (!stream_active() && !poll_left) imu_poll(); /* its probe/retry blocks the loop 10-25 ms every 2 s: a read reply is then stamped late (a 15 deg glitch at 1600 RPM) */
        if (now_us() - blink > 250000) { /* 2 Hz: the bridge is alive */
            blink = now_us();
            led_toggle();
        }
    }
}
