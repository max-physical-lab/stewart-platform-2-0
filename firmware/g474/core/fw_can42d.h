/* SERVO42D CAN frames (docs/hardware/servo42d/01-protocol.md; the Python reference, removed in 92f2ebd1,
 * was Servo.frame): CAN id = the drive's address (leg + 1), data big-endian, last byte
 * CRC = (id + every data byte before it) & 0xFF. */
#ifndef FW_CAN42D_H
#define FW_CAN42D_H
#include "fw_cfg.h"

typedef struct {
    uint16_t id;
    uint8_t dlc;
    uint8_t d[8];
} fw_frame;

/* F5 absolute coordinate: speed RPM, acc, absAxis counts (int24, saturated: true if it was clipped) */
bool can42d_f5(fw_frame *f, uint8_t id, uint16_t rpm, uint8_t acc, int32_t counts);
void can42d_make(fw_frame *f, uint8_t id, const uint8_t *payload, uint8_t n); /* payload + CRC */
void can42d_f3(fw_frame *f, uint8_t id, bool on);          /* enable / disable (replies) */
void can42d_cmd(fw_frame *f, uint8_t id, uint8_t code);    /* one-byte commands: 0x92 zero, 0xF7 stop, 0x3D clear, reads */
void can42d_cfg_read(fw_frame *f, uint8_t id, uint8_t code, int sub); /* 0x00 code [sub]: sub < 0 none */
void can42d_stall(fw_frame *f, uint8_t id, bool on, uint16_t time_units, uint16_t err_counts); /* 0x9D */
void can42d_silence(fw_frame *f, uint8_t id, uint32_t ms); /* 0x98 heartbeat protection */

/* the F5 target of motor angle x (rad): whole counts, nearest, halves up (balance/f5slots.py quant) */
int64_t can42d_quant(double x);

typedef struct {
    uint8_t code;    /* first data byte */
    uint8_t dlc;
    bool crc_ok;
    int64_t val;     /* 0x31/0x35: the int48; 0x3A/0x3E and writes: the status byte */
    uint8_t body[6]; /* the bytes between code and CRC */
} fw_reply;

bool can42d_parse(uint8_t id, const uint8_t *d, uint8_t dlc, fw_reply *r); /* false: bad CRC or empty */
#endif
