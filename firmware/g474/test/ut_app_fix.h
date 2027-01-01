/* The mock port of fw_app and the PC's side of its tests (ut_app.c, ut_app_health.c): the rig every test reads and drives, the link's
 * callbacks, the bodies the PC sends and the chip's frames as the PC reads them. Definitions: ut_app_fix.c. */
#ifndef UT_APP_FIX_H
#define UT_APP_FIX_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fw_app.h"

#define TEST_FW_ID 0x1234ABCDu

#define OUT_MAX 256

/* REPLY body offsets: type, seq, ok, text (a length byte, then the text) */
#define RP_SEQ 1
#define RP_OK 3
#define RP_LEN 4
#define RP_TEXT 5

typedef struct {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    bool droppable;
} up_frame;

typedef struct {
    fw_app a;
    up_frame out[OUT_MAX];
    int nout;                       /* every write, the ones past OUT_MAX included */
    bool accept;                    /* what usb_write answers */
    uint8_t tec[FW_BUSES], rec[FW_BUSES];
    int ec_calls;
    char lines[8][64];
    int nlines;
    char aux[80];                   /* the last line written to the ESP */
    int naux;
    bool aux_full;                  /* aux_write refuses (its transmit buffer is full) */
} rig;

extern rig r;

void ua_start_link(fw_reset reset, bool with_console, bool with_esp);
void ua_start(fw_reset reset, bool with_console);
void ua_put16(uint8_t *p, uint16_t v);
size_t ua_body_target(uint8_t *b, int64_t tag_us);
size_t ua_body_power(uint8_t *b, uint16_t seq, int action, int leg);
size_t ua_body_config(uint8_t *b, uint16_t seq, const uint8_t *addr);
size_t ua_body_aux(uint8_t *b, uint16_t seq, const char *text);
size_t ua_body_origin(uint8_t *b, uint16_t seq);
size_t ua_body_motion(uint8_t *b, uint16_t seq, uint32_t epoch); /* MOTION: seq, the hold it ends (SC3, #1199) */
size_t ua_host_frame(uint8_t *out, const uint8_t *body, size_t n, bool bad_crc);
void ua_send(double now, const uint8_t *body, size_t n, bool bad_crc);
bool ua_up(int i, uint8_t *body, size_t *len);
uint16_t ua_rd16(const uint8_t *p);
uint32_t ua_rd32(const uint8_t *p);
bool ua_reply_is(int i, uint16_t seq, bool ok, const char *text);
#if FW_ESP
void ua_esp_line(double now, uint32_t seq);
#endif

#endif
