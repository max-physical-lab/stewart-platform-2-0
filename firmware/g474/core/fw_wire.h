/* The PC <-> G474 USB link's bytes (a CDC stream). The Python reference is host/g474wire.py: the two
 * encoders are compared byte for byte (tests/test_g474c_wire.py).
 *
 * A frame is COBS(payload ++ CRC16) ++ 0x00. CRC16 = CRC-CCITT-FALSE (poly 0x1021, init 0xFFFF) over the
 * payload, appended little-endian. COBS keeps 0x00 out of the body, so a reader that joined the stream
 * late, or lost bytes, finds the next frame at the next 0x00. Numbers are little-endian, doubles IEEE-754.
 *
 *   PC -> G474   0x01 HOST    flags u8 (bit0 tagged) seq u16 | tag f64 | q f64[6]     host time tag, six crank angles (rad)
 *                0x02 POWER   action u8 (0 enable, 1 release, 2 stop, 3 clear) seq u16
 *                0x03 CAL     pad u8[3] | abs_zero f64[6] | land f64[6]               the factory calibration
 *                0x04 HELLO?  (nothing)                                                answer with HELLO
 *   G474 -> PC   0x81 STATUS  state u8 flags u8 n u8 | now f64 | off f64 | drive u8[6] | host_seq u16 | host_lost u16
 *                             | t f64[6] | q f64[6] | fw_id u32       one per F5 timer tick (host/machine.py Status)
 *                0x82 TEXT     kind u8 (0 fault, 1 refused) len u8 | bytes             why the machine is in fault / a command was refused
 *                0x83 ALARM    bus u8 | alerts u32 t_us u32 last_tx_us u32 last_rx_us u32 | outstanding u8   (the ESP32 bridge's "A" line)
 *                0x84 GIVEUP   leg u8 | t_us u32 | n u8                                 (its "X" line: n requests unanswered 150 ms)
 *                0x85 BUSSTAT  bus u8 state u8 tec u8 rec u8 | rx_missed u32 bus_err u32 arb_lost u32 tx_failed u32  (its "S" line)
 *                0x86 HELLO    version u8 reset_cause u8 pad u8 | fw_id u32 */
#ifndef FW_WIRE_H
#define FW_WIRE_H
#include "fw_core.h"

#define FW_WIRE_VERSION 1
#define FW_WIRE_MAX 256 /* the longest payload (CAL is 100, STATUS 130) plus its CRC, COBS-coded */

enum { MSG_HOST = 0x01, MSG_POWER = 0x02, MSG_CAL = 0x03, MSG_HELLO_REQ = 0x04, MSG_STATUS = 0x81, MSG_TEXT = 0x82,
       MSG_ALARM = 0x83, MSG_GIVEUP = 0x84, MSG_BUSSTAT = 0x85, MSG_HELLO = 0x86 };

uint16_t fw_crc16(const uint8_t *p, size_t n);
size_t fw_cobs_encode(const uint8_t *in, size_t n, uint8_t *out);          /* out: at most n + n/254 + 1 */
size_t fw_cobs_decode(const uint8_t *in, size_t n, uint8_t *out);          /* 0: malformed */
size_t fw_wire_frame(const uint8_t *payload, size_t n, uint8_t *out);      /* payload -> the bytes on the wire (with the 0x00) */

typedef struct {
    uint8_t buf[FW_WIRE_MAX + 8];
    size_t n;
    bool overflow;
    uint32_t frames, bad;
    uint8_t payload[FW_WIRE_MAX];
} fw_deframer;

void fw_deframer_init(fw_deframer *d);
/* one byte of the stream; the payload length when it completed a good frame (d->payload), else 0 */
size_t fw_deframer_push(fw_deframer *d, uint8_t b);

/* message builders: the payload (not framed); each returns its length */
size_t fw_msg_status(const fw_status_t *s, uint8_t flags, uint16_t host_seq, uint16_t host_lost, uint32_t fw_id, uint8_t *out);
size_t fw_msg_text(int kind, const char *text, uint8_t *out);
size_t fw_msg_alarm(int bus, uint32_t alerts, uint32_t t_us, uint32_t tx_us, uint32_t rx_us, int outstanding, uint8_t *out);
size_t fw_msg_giveup(int leg, uint32_t t_us, int n, uint8_t *out);
size_t fw_msg_busstat(int bus, int state, int tec, int rec, uint32_t rx_missed, uint32_t bus_err, uint32_t arb_lost,
                      uint32_t tx_failed, uint8_t *out);
size_t fw_msg_hello(int reset_cause, uint32_t fw_id, uint8_t *out);

typedef struct {
    int type;
    bool tagged;
    uint16_t seq;
    int action;
    double tag, q[FW_N], abs_zero[FW_N], land[FW_N];
} fw_down;

bool fw_msg_parse_down(const uint8_t *p, size_t n, fw_down *m); /* false: unknown type or wrong length */
#endif
