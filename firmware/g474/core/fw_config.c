/* The wiring the host tells the G474 at every connect (host/wire.py CONFIG, host/calib.py): each leg's drive
 * address, which way +q turns it, and the whole crank turns its boot residue is off. The firmware keeps
 * nothing across a reset: until the first CONFIG it does not know which address is which leg, so it does not boot. */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"

#define MAX_TURNS 40 /* host/calib.py MAX_TURNS */

uint32_t fw_crc32(const uint8_t *p, size_t n) { /* zlib.crc32 */
    uint32_t c = 0xFFFFFFFFu;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++) c = c & 1 ? (c >> 1) ^ 0xEDB88320u : c >> 1;
    }
    return ~c;
}

int fw_leg_of(const fw_t *f, int bus, unsigned id) {
    for (int i = 0; i < FW_N; i++)
        if (f->addr[i] == id && f->bus_of[i] == bus) return i;
    return -1;
}

static bool refuse(fw_t *f, const char *why) {
    snprintf(f->err, sizeof f->err, "config: %s", why);
    return false;
}

/* struct.pack("<6B6b6h", ...): what the host's crc32 is over */
static uint32_t config_crc(const uint8_t *addr, const int8_t *sign, const int16_t *turns) {
    uint8_t raw[24];
    memcpy(raw, addr, 6);
    memcpy(raw + 6, sign, 6);
    for (int i = 0; i < FW_N; i++) {
        raw[12 + 2 * i] = (uint8_t)(turns[i] & 0xFF);
        raw[13 + 2 * i] = (uint8_t)((uint16_t)turns[i] >> 8);
    }
    return fw_crc32(raw, sizeof raw);
}

bool fw_config(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, const int16_t *turns) {
    unsigned seen = 0;
    for (int i = 0; i < FW_N; i++) {
        if (addr[i] < 1 || addr[i] > FW_N || (seen >> addr[i] & 1)) return refuse(f, "addresses must be 1-6, each once");
        seen |= 1u << addr[i];
        if (sign[i] != 1 && sign[i] != -1) return refuse(f, "a sign is +1 or -1");
        if (turns[i] > MAX_TURNS || turns[i] < -MAX_TURNS) return refuse(f, "a turn count is within +-40");
    }
    /* the wiring is never re-mapped under power: only while the machine is booting (a boot waiting for it, or one under
     * way) or off. Anywhere else the answer is no, even for the wiring it already has (nothing to resend then). */
    if (f->state != FW_OFF && f->state != FW_BOOTING) return refuse(f, "the machine is not off or booting: Release first");
    uint32_t crc = config_crc(addr, sign, turns);
    if (f->cal_valid && crc == f->cfg_crc) return true; /* the host asking again (its reply was lost) */
    if (f->cal_valid) { /* another wiring: start over, as a reset would (the USB link stays; an unsafe reset is remembered) */
        fw_cfg_t c = f->cfg;
        fw_port p = f->port;
        bool unsafe = f->unsafe;
        char why[FW_FAULT_LEN];
        memcpy(why, f->unsafe_why, sizeof why);
        fw_init(f, &c, &p, now);
        f->unsafe = unsafe;
        memcpy(f->unsafe_why, why, sizeof why);
    }
    static const double zero[FW_N];
    fw_set_cal(f, zero, zero); /* the encoders' own zero; their error is the host's (calibration.json "zero") */
    f->use_turns = true;
    f->cfg_crc = crc;
    int n[FW_NB] = {0};
    for (int i = 0; i < FW_N; i++) {
        int b = (addr[i] - 1) / 2;
        f->addr[i] = addr[i];
        f->bus_of[i] = (uint8_t)b;
        f->cfg.sign[i] = sign[i];
        f->turns[i] = turns[i];
        f->bus[b].legs[n[b]++] = i;
    }
    return true;
}
