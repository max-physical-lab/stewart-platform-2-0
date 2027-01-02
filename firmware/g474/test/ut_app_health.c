/* The HEALTH frame's tests (fw_app.c fw_app_report, fw_wire.c fw_wire_health): its counters and uptime, the ESP link's counts, the
 * ambiguity tail (the legs the host names) and the downlink drops a bad CRC leaves (#519). The rig is ut_app_fix.c. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "fw_app.h"
#include "fw_internal.h"
#include "ut.h"
#include "ut_app_fix.h"

/* HEALTH body offsets (fw_wire_health): type, seq, five u32 counters, six x five per-leg u32 arrays, tec[2], rec[2], reset, up_ms, turns[6], turns_crc,
 * then the ESP link's seven u32 (bytes, good, bad, uart_err, gaps, last_seq, age_ms) */
#define HE_SEQ 1
#define HE_TEC 143
#define HE_REC 145
#define HE_RESET 147
#define HE_UP 148
#define HE_AUX 168
#define HE_AMB 210 /* the ambiguity tail (wire rev 3, after the motor's): the mask u8, then six Δ int16 in tenths (fw_app.c copies them from the legs) */
#define HE_TGT 246 /* the TARGET-drops tail (three u32: late, rejected, slewed, #1158) */
#define HE_LEN 258 /* with the fan's tail (level, pm, duty u16, kick u8), the motor supply's (on u8, ms u32, dwell_ms u16), the ambiguity's (mask, six int16), the downlink drops (4 u32, #519), the host silences' (u32, u8, u16: #945) and the TARGET drops (3 u32, #1158) */

static void health_goes_out_every_80_status_ticks_and_is_not_droppable(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_LOWPOWER, false);
    r.tec[0] = 7; r.tec[1] = 9; r.rec[0] = 3; r.rec[1] = 4;
    r.a.core.usb_late = 5; r.a.core.usb_rejected = 6; r.a.core.usb_slewed = 7; /* (#1158) */
    for (int i = 0; i < FW_HEALTH_TICKS - 1; i++) fw_app_report(&r.a);
    CHECK(r.nout == FW_HEALTH_TICKS - 1 && r.ec_calls == 0 && r.a.health_sent == 0);
    fw_app_report(&r.a); /* the 80th tick: its STATUS, then the HEALTH */
    CHECK(r.nout == FW_HEALTH_TICKS + 1 && r.ec_calls == FW_BUSES);
    CHECK(ua_up(FW_HEALTH_TICKS, b, &n) && b[0] == WT_HEALTH && n == HE_LEN && ua_rd16(b + HE_SEQ) == 1);
    CHECK(!r.out[FW_HEALTH_TICKS].droppable);    /* not droppable: the STATUS just written is still in flight */
    CHECK(b[HE_TEC] == 7 && b[HE_TEC + 1] == 9 && b[HE_REC] == 3 && b[HE_REC + 1] == 4); /* the FDCAN error counters, per bus */
    CHECK(b[HE_RESET] == FW_RESET_LOWPOWER);     /* why the chip came up, latched at boot */
    CHECK(ua_rd32(b + HE_TGT) == 5 && ua_rd32(b + HE_TGT + 4) == 6 && ua_rd32(b + HE_TGT + 8) == 7); /* the TARGET drops (#1158) */
    CHECK(r.a.health_sent == 1);
    fw_app_report(&r.a); /* the next tick is a STATUS alone */
    CHECK(ua_up(FW_HEALTH_TICKS + 1, b, &n) && b[0] == WT_STATUS && r.ec_calls == FW_BUSES);
}

static void health_up_ms_counts_from_the_boot_on_the_core_clock(void) {
    uint8_t body[40], b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_POWER, false);
    size_t bn = ua_body_target(body, FW_NONE_US);
    ua_send(12.5, body, bn, false); /* a TARGET at t = 12.5 s moves the core's clock there */
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    CHECK(ua_up(FW_HEALTH_TICKS, b, &n) && b[0] == WT_HEALTH && ua_rd32(b + HE_UP) == 2500);
}


static void the_esp_link_counts_reach_health_and_the_g474_answers_once_a_second(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_POWER, false);
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    CHECK(ua_up(FW_HEALTH_TICKS, b, &n) && n == HE_LEN && ua_rd32(b + HE_AUX) == 0 && ua_rd32(b + HE_AUX + 24) == FW_AUX_NEVER); /* nothing yet: age never */
    ua_esp_line(10.0, 5);
    ua_esp_line(10.02, 6);
    ua_esp_line(10.08, 9);                                            /* 7 and 8 lost: two gaps */
    const char *noise = "$ESP,1,2*00\r\n$G474,3*";              /* a bad checksum, and a line cut short by the next */
    fw_app_aux_rx(&r.a, 10.09, (const uint8_t *)noise, strlen(noise), 2);
    ua_esp_line(10.1, 10);
    uint32_t bytes = r.a.aux.bytes;
    r.a.core.now = 10.35;                                          /* the core's clock: 250 ms after the last good line */
    r.nout = 0;
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    CHECK(ua_up(FW_HEALTH_TICKS, b, &n) && n == HE_LEN);
    CHECK(ua_rd32(b + HE_AUX) == bytes && ua_rd32(b + HE_AUX + 4) == 4 && ua_rd32(b + HE_AUX + 8) == 2 && ua_rd32(b + HE_AUX + 12) == 2);
    CHECK(ua_rd32(b + HE_AUX + 16) == 2 && ua_rd32(b + HE_AUX + 20) == 10 && ua_rd32(b + HE_AUX + 24) == 250);
    CHECK(r.naux == 0);
    for (int i = 2 * FW_HEALTH_TICKS; i < FW_AUX_TICKS; i++) fw_app_report(&r.a);
    CHECK(r.naux == 1 && strcmp(r.aux, "$G474,0*6C\r\n") == 0);   /* the 800th tick: the G474's first line */
    nmea_rx back = {0};
    int good = 0;
    for (const char *p = r.aux; *p; p++) good += nmea_feed(&back, *p);
    CHECK(good == 1 && strcmp(back.buf, "G474,0") == 0);
}


static void a_frame_with_a_bad_crc_is_dropped_and_the_stream_goes_on(void) {
    uint8_t body[16];
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_origin(body, 31), true);
    CHECK(r.a.bad_frames == 1 && r.a.configs == 0 && r.nout == 0);
    CHECK(r.a.de.crc == 1 && r.a.de.cobs + r.a.de.overrun + r.a.de.other == 0); /* named by its cause (#519) */
    ua_send(1.01, body, ua_body_origin(body, 32), false);
    CHECK(r.a.bad_frames == 1 && r.a.configs == 1);
    CHECK(ua_reply_is(0, 32, false, "config: origin: no CONFIG yet"));
    r.nout = 0; /* the HEALTH frame carries the cause: its tail is cobs, crc, overrun, other (the 16 bytes before the host-silence tail's last 11 and the TARGET drops' 12, #1158) */
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    bool found = false;
    for (int i = 0; i < r.nout; i++) {
        uint8_t b[FW_WIRE_OUT];
        size_t n;
        if (ua_up(i, b, &n) && b[0] == WT_HEALTH) {
            found = true;
            CHECK(ua_rd32(b + n - 35) == 0 && ua_rd32(b + n - 31) == 1 && ua_rd32(b + n - 27) == 0 && ua_rd32(b + n - 23) == 0);
        }
    }
    CHECK(found);
}


static void an_ambiguous_leg_is_named_in_the_health_field_the_host_reads(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n = 0;
    double q = 0.0;
    ua_start(FW_RESET_LOWPOWER, false);
    const double turn = FW_TWO_PI / r.a.core.cfg.ratio[0];
    r.a.core.leg[2].q_ref = 0.40 * turn; /* 0.40 of a turn from the residue 0: past the window (AMBIGUOUS), so fw_turn_pick refuses leg 2 for real */
    CHECK(!fw_turn_pick(&r.a.core, 2, 0.0, &q) && r.a.core.leg[2].amb);
    r.nout = 0;
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a); /* the copy loop in fw_app.c runs at the HEALTH tick */
    int i = 0;
    while (i < r.nout && !(ua_up(i, b, &n) && b[0] == WT_HEALTH)) i++;
    CHECK(i < r.nout && n == HE_LEN);
    CHECK(b[HE_AMB] == 0x04);                                /* bit 2 only: the one leg refused */
    CHECK((int16_t)ua_rd16(b + HE_AMB + 1 + 2 * 2) == -90);     /* its Δ: -9.0 deg, the tenths the fault text prints */
    CHECK((int16_t)ua_rd16(b + HE_AMB + 1 + 2 * 0) == 0 && (int16_t)ua_rd16(b + HE_AMB + 1 + 2 * 3) == 0); /* the clear legs carry nothing */
}


static void an_ambiguous_leg_is_named_after_the_fault_text_is_full_of_no_reply_causes(void) {
    /* #513: the text is 192 bytes and a cause that does not fit used to be cut; the leg is named by HEALTH whatever the text holds, and the
     * text keeps the ambiguous cause (the oldest of the others goes first) */
    uint8_t b[FW_WIRE_OUT];
    size_t n = 0;
    double q = 0.0;
    ua_start(FW_RESET_LOWPOWER, false);
    for (int i = 0; i < 8; i++) fw_say(&r.a.core, "legs [0, 1, 3, 4, 5]: no reply to the boot's request (it is asked again), the drive may be without power");
    const double turn = FW_TWO_PI / r.a.core.cfg.ratio[0];
    r.a.core.leg[2].q_ref = 0.40 * turn;
    CHECK(!fw_turn_pick(&r.a.core, 2, 0.0, &q) && r.a.core.leg[2].amb);
    r.nout = 0;
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    int i = 0;
    while (i < r.nout && !(ua_up(i, b, &n) && b[0] == WT_HEALTH)) i++;
    CHECK(i < r.nout && n == HE_LEN && b[HE_AMB] == 0x04);
    CHECK((int16_t)ua_rd16(b + HE_AMB + 1 + 2 * 2) == -90);
    CHECK(strstr(r.a.core.fault, "ambiguous") != NULL); /* (the human text keeps it too) */
}

void ut_app_health(void) {
    health_goes_out_every_80_status_ticks_and_is_not_droppable();
    health_up_ms_counts_from_the_boot_on_the_core_clock();
    the_esp_link_counts_reach_health_and_the_g474_answers_once_a_second();
    a_frame_with_a_bad_crc_is_dropped_and_the_stream_goes_on();
    an_ambiguous_leg_is_named_in_the_health_field_the_host_reads();
    an_ambiguous_leg_is_named_after_the_fault_text_is_full_of_no_reply_causes();
}
#else
typedef int ut_app_health_is_for_another_machine;
#endif
