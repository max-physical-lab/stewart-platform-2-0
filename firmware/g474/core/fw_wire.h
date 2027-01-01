/* The PC <-> G474 USB wire: host/link/wire.py is the one spec owner (its docstring is the spec), this is its C end. The two
 * encoders and the two decoders are compared byte for byte (tests/test_g474c_wire.py).
 *
 * A frame is COBS(type u8, payload, crc16 u16) 0x00, little-endian, crc16 = CRC-16/CCITT-FALSE over type +
 * payload. A frame that is too long, mis-coded, mis-sized or fails its CRC is dropped and counted (`bad`),
 * never half-parsed. Down (PC -> G474): TARGET (host tag, six crank angles), POWER, CONFIG, ORIGIN, AUX (a line for the ESP32-C3), FAN (the cooling fan's level), MPWR (the motor supply).
 * Up: STATUS (one per F5 timer tick), REPLY (to a POWER, CONFIG, ORIGIN or AUX; a refused FAN), HEALTH, AUXLINE (a line from the ESP32-C3), FANST (the answer to a FAN), MPWRST (the answer to an MPWR),
 * FDIAG (a follow fault's diagnosis). */
#ifndef FW_WIRE_H
#define FW_WIRE_H
#include "fw_core.h"
#include "fw_fan.h"
#include "fw_mpwr.h"

#define FW_MAX_FRAME 512         /* host/link/wire.py MAX_FRAME: a frame's bytes before COBS */
#define FW_MAX_TEXT 200          /* host/link/wire.py MAX_TEXT */
#define FW_WIRE_OUT 340          /* the longest frame we send: a STATUS with 200 bytes of text, COBS-coded, plus its 0x00 */
#define FW_NONE_US INT64_MIN     /* "none yet" (a NaN time) */
#define FW_AUX_TEXT 60           /* AUX, AUXLINE: a line body's bytes at most (firmware/common/nmea_line.h: NMEA_MAX less `*HH` and a margin; fw_app.c checks it) */

/* STATUS flags (host/link/wire.py): bit 0 clearable; bit 1 the core runs the drive heartbeat (fw_ping.c), and then bit 2 + i = leg i's drive is back
 * (it has no crank angle and answered the heartbeat lately: fw_status_t.back). A reader that knows only bit 0 (the layout before #412) reads the same frame. */
#define FW_ST_CLEARABLE 0x01
#define FW_ST_PINGS 0x02
#define FW_ST_BACK_SHIFT 2

enum { WT_NONE = 0, WT_TARGET = 0x01, WT_POWER = 0x02, WT_CONFIG = 0x03, WT_ORIGIN = 0x04, WT_AUX = 0x05, WT_FAN = 0x06, WT_MPWR = 0x07, WT_LIGHT = 0x08, WT_MOTION = 0x09, WT_STATUS = 0x81, WT_REPLY = 0x82, WT_HEALTH = 0x83, WT_AUXLINE = 0x84, WT_FANST = 0x85, WT_MPWRST = 0x86, WT_LIGHTST = 0x87, WT_FDIAG = 0x88 };

uint16_t fw_crc16(const uint8_t *p, size_t n);
size_t fw_cobs_encode(const uint8_t *in, size_t n, uint8_t *out); /* out: at most n + n/254 + 1 */
size_t fw_cobs_decode(const uint8_t *in, size_t n, uint8_t *out, bool *ok);

typedef struct {
    int type;                    /* WT_TARGET, WT_POWER, WT_CONFIG, WT_ORIGIN, WT_AUX, ... */
    uint16_t seq;                /* POWER, CONFIG, ORIGIN, AUX, MOTION */
    uint32_t epoch;              /* MOTION: the host-silence hold it ends (HEALTH quiet's count) */
    int64_t tag_us;              /* TARGET: the host clock at the frame's tick (FW_NONE_US: none) */
    float q[FW_N];               /* TARGET: crank rad */
    int action;                  /* POWER: FW_POWER_ENABLE.. */
    int leg;                     /* POWER reboot: which drive (0-5) */
    uint8_t addr[FW_N];          /* CONFIG */
    int8_t sign[FW_N];
    int16_t turns[FW_N];         /* CONFIG; ORIGIN (FW_NO_TURN: that leg is left alone) */
    uint16_t current[FW_N];      /* mA: each drive's working current (0x83) */
    uint8_t ref_mask;            /* CONFIG's optional tail (none: 0): bit i = leg i's q_ref is given */
    float q_ref[FW_N];           /* CONFIG tail: where the host last saw each crank at rest, in the frame we report (crank rad) */
    char aux[FW_AUX_TEXT + 1];   /* AUX: the line body for the ESP (NUL-terminated; the G474 adds $, the checksum and CRLF) */
    uint16_t fan_level;          /* FAN: the fan's level per mille of its window, FW_FAN_QUERY to only ask (any other value above FW_FAN_LEVEL_MAX is refused by the app) */
    uint16_t light_level;        /* LIGHT: the lamp's duty per mille, FW_LIGHT_QUERY to only ask (any other value above FW_LIGHT_LEVEL_MAX is refused by the app) */
    uint8_t mpwr_level;          /* MPWR: the motor supply's level, FW_MPWR_OFF / FW_MPWR_ON / FW_MPWR_QUERY (fw_mpwr.h; any other value is refused by the app) */
} fw_down;

typedef struct {
    uint8_t buf[2 * FW_MAX_FRAME + 8];
    size_t n;
    uint32_t frames, bad;        /* good frames / frames dropped: bad is the sum of the four causes below */
    uint32_t cobs, crc, overrun, other; /* (#519) a dropped frame by its cause: COBS does not decode; the CRC is wrong; longer than a frame (noise, a missing delimiter);
                                         * a body too short or of no type, or a session that ended inside a frame (fw_deframer_cut) */
} fw_deframer;

void fw_deframer_init(fw_deframer *d);
/* the stream was cut inside a frame (the session that sent it closed): the half frame is dropped and counted as `other` */
void fw_deframer_cut(fw_deframer *d);
/* one byte of the stream: the message type when it completed a good frame (parsed into *m), else WT_NONE */
int fw_deframer_push(fw_deframer *d, uint8_t b, fw_down *m);

/* the frames we send; each returns the bytes to write (with the closing 0x00) */
/* the per-leg health counters, every FW_HEALTH_TICKS STATUS (10 Hz): the lifetime counts since boot, each the low 32 bits */
#define FW_BUSES FW_NB /* the CAN buses (the port's bus index 0..FW_NB-1; hal_can.h CAN_N) */
typedef struct {
    uint32_t f5_deferred, f5_clipped, stray, bad_crc, tx_refused;
    uint32_t asks[FW_N], misses[FW_N], skips[FW_N], slips[FW_N], giveups[FW_N];
    uint8_t tec[FW_BUSES], rec[FW_BUSES];  /* each bus' FDCAN error counters now (TEC 0-255, REC 0-127): the port reads them */
    uint8_t reset;                         /* why the chip came up (fw_reset: power, pin, software, watchdog, low-power), latched at boot: a host that connects late still reads it */
    uint32_t up_ms;                        /* ms since boot (wraps at 49 d): a value lower than the last HEALTH's is a reboot the link never saw */
    int16_t turns[FW_N];                   /* the whole turns each leg's last origin took (fw_t.picked: a continuity pick may differ from CONFIG's) */
    uint32_t turns_crc;                    /* the CONFIG CRC with those turns: the STATUS CRC once the host makes them its own (ORIGIN); == it while none differs */
    /* the ESP32-C3 link on USART3 (fw_aux.h): bytes, good and bad lines, UART receive errors, missed ESP lines, the last ESP seq,
     * ms since its last good line (FW_AUX_NEVER: none since boot) */
    uint32_t aux_bytes, aux_good, aux_bad, aux_uart_err, aux_gaps, aux_last_seq, aux_age_ms;
    fw_fan_state fan; /* the cooling fan now (fw_fan.h): the tail whose presence is the fan capability (host/link/wire.py HEALTH) */
    fw_mpwr_state mpwr; /* the motor supply now (fw_mpwr.h): the tail after the fan's, whose presence is the motor supply's capability */
    uint8_t amb_mask;   /* the whole-turn ambiguity (wire rev 3, the tail after the motor's): bit i = leg i's last origin was refused as ambiguous */
    int16_t amb_tenths[FW_N]; /* with its bit: that refusal's Δ in tenths of a degree (the fault text's number); 0 where the bit is clear */
    uint32_t down_cobs, down_crc, down_overrun, down_other; /* the downlink frames the G474 dropped, by cause (fw_deframer: the tail after the ambiguity's, #519) */
    uint32_t quiet_n;                       /* host silences begun (fw_cfg.h FW_USB_QUIET; the tail after the downlink's, #945) */
    uint8_t quiet_now;                      /* 1: the host is quiet now (host_quiet): held at the measured pose; 0: not */
    uint16_t quiet_max_ms;                  /* the longest silence the host came back from */
    uint32_t tgt_late;                      /* TARGETs dropped as late/replayed or older than the silence budget (fw_admit.c; the tail after the silences', #1158) */
    uint32_t tgt_rejected;                  /* TARGETs refused: no crank angle, outside the envelope, or over the acceleration limit (a fault each) */
    uint32_t tgt_slewed;                    /* TARGETs cut to the slew limit (taken, clipped) */
} fw_health_t;

size_t fw_wire_health(uint8_t *out, uint16_t seq, const fw_health_t *h);
size_t fw_wire_status(uint8_t *out, uint16_t seq, const fw_status_t *s, uint32_t fw_id, uint32_t cfg_crc, uint16_t tgt, uint16_t ack);
size_t fw_wire_reply(uint8_t *out, uint16_t seq, bool ok, const char *text);
/* a line the ESP sent that is not its heartbeat (its body, checksum checked): `seq` counts these lines, so a gap is one the USB lost */
size_t fw_wire_auxline(uint8_t *out, uint16_t seq, const char *body);
/* the answer to a FAN (seq: the FAN's): the fan as the board has it now */
size_t fw_wire_fanst(uint8_t *out, uint16_t seq, const fw_fan_state *s);
/* the answer to an MPWR (seq: the MPWR's): the motor supply as the board has it now */
size_t fw_wire_mpwrst(uint8_t *out, uint16_t seq, const fw_mpwr_state *s);
#define FW_LIGHT_QUERY 0xFFFFU /* a LIGHT level that only asks */
/* the answer to a LIGHT (seq: the LIGHT's): the lamp's duty per mille now */
size_t fw_wire_lightst(uint8_t *out, uint16_t seq, uint16_t level);
/* a follow fault's diagnosis, once it is over: every register with its times and the drive's bytes (#1866) */
size_t fw_wire_fdiag(uint8_t *out, const fw_diagrec *d);
#endif
