#include "fw_can42d.h"

#include <string.h>

static uint8_t crc_of(uint8_t id, const uint8_t *d, uint8_t n) {
    unsigned s = id;
    for (uint8_t i = 0; i < n; i++) s += d[i];
    return (uint8_t)(s & 0xFF);
}

void can42d_make(fw_frame *f, uint8_t id, const uint8_t *payload, uint8_t n) {
    f->id = id;
    f->dlc = (uint8_t)(n + 1);
    memset(f->d, 0, sizeof f->d);
    memcpy(f->d, payload, n);
    f->d[n] = crc_of(id, payload, n);
}

bool can42d_f5(fw_frame *f, uint8_t id, uint16_t rpm, uint8_t acc, int32_t counts) {
    bool clipped = counts > 8388607 || counts < -8388607;
    if (clipped) counts = counts > 0 ? 8388607 : -8388607;
    uint32_t a = (uint32_t)counts & 0xFFFFFFu;
    uint8_t p[7] = {0xF5, (uint8_t)(rpm >> 8), (uint8_t)rpm, acc, (uint8_t)(a >> 16), (uint8_t)(a >> 8), (uint8_t)a};
    can42d_make(f, id, p, 7);
    return clipped;
}

void can42d_f3(fw_frame *f, uint8_t id, bool on) {
    uint8_t p[2] = {0xF3, on ? 1 : 0};
    can42d_make(f, id, p, 2);
}

void can42d_cmd(fw_frame *f, uint8_t id, uint8_t code) { can42d_make(f, id, &code, 1); }

void can42d_cfg_read(fw_frame *f, uint8_t id, uint8_t code, int sub) {
    uint8_t p[3] = {0x00, code, (uint8_t)sub};
    can42d_make(f, id, p, sub < 0 ? 2 : 3);
}

void can42d_stall(fw_frame *f, uint8_t id, bool on, uint16_t time_units, uint16_t err_counts) {
    uint8_t p[6] = {0x9D, on ? 1 : 0, (uint8_t)(time_units >> 8), (uint8_t)time_units, (uint8_t)(err_counts >> 8),
                    (uint8_t)err_counts};
    can42d_make(f, id, p, 6);
}

void can42d_silence(fw_frame *f, uint8_t id, uint32_t ms) {
    uint8_t p[5] = {0x98, (uint8_t)(ms >> 24), (uint8_t)(ms >> 16), (uint8_t)(ms >> 8), (uint8_t)ms};
    can42d_make(f, id, p, 5);
}

int64_t can42d_quant(double x) {
    double q = FW_ABS_AXIS / FW_TWO_PI;
    double v = x * q + 0.0;
    return (int64_t)floor(v + 0.5);
}

bool can42d_parse(uint8_t id, const uint8_t *d, uint8_t dlc, fw_reply *r) {
    memset(r, 0, sizeof *r);
    if (dlc < 2 || dlc > 8 || crc_of(id, d, (uint8_t)(dlc - 1)) != d[dlc - 1]) return false;
    r->code = d[0];
    r->dlc = dlc;
    r->crc_ok = true;
    size_t body = (size_t)dlc - 2;
    memcpy(r->body, d + 1, body > 6 ? 6 : body);
    if (dlc == 8) { /* int48, big-endian, signed */
        uint64_t u = 0;
        for (int i = 1; i <= 6; i++) u = (u << 8) | d[i];
        r->val = (int64_t)(u << 16) >> 16;
    } else if (dlc >= 3) {
        r->val = d[1];
    }
    return true;
}
