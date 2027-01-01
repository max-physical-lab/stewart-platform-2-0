/* fw_app (firmware/g474/core/fw_app.c) over a mock port: the PC's commands reach the core and each gets its REPLY (the core's refusal text
 * included), the ack and TARGET counts reach STATUS, STATUS and HEALTH carry the chip's identity and state, and a host session that
 * ended mid-frame does not glue its half to the next session's first command. The frames are built and checked with the wire's own
 * CRC and COBS, and the layouts below are fw_wire.c's (the Python parity tests pin the bytes). The core is kept off ON here (that needs
 * the scripted drives, ut_stop.c); the admission and power rules have their own tests. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "fw_app.h"
#include "ut.h"
#include "ut_app_fix.h"

/* STATUS body offsets (fw_wire_status): type, seq, state, clearable, fw_id, cfg_crc, now, off, t[6], q[6], drive[6], tgt, ack, qok, text */
#define ST_SEQ 1
#define ST_STATE 3
#define ST_FWID 5
#define ST_CRC 9
#define ST_TGT 107
#define ST_ACK 109

void ut_app_health(void);

static void a_non_power_reset_is_said_on_the_console_and_a_power_up_is_not(void) {
    ua_start(FW_RESET_POWER, true);
    CHECK(r.nlines == 0);
    ua_start(FW_RESET_PIN, true);
    CHECK(r.nlines == 1 && strcmp(r.lines[0], "E reset by the NRST pin\n") == 0);
    ua_start(FW_RESET_WATCHDOG, true);
    CHECK(r.nlines == 1 && strcmp(r.lines[0], "E watchdog reset\n") == 0);
    ua_start(FW_RESET_SOFTWARE, false); /* the console is optional: no line, no crash */
    CHECK(r.nlines == 0 && r.a.reset == FW_RESET_SOFTWARE);
}

static void status_carries_the_identity_and_the_state_of_the_chip(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_POWER, false);
    fw_app_report(&r.a);
    CHECK(ua_up(0, b, &n) && b[0] == WT_STATUS && ua_rd16(b + ST_SEQ) == 1);
    CHECK(r.out[0].droppable);                   /* a STATUS may be dropped: the next tick says it again */
    CHECK(b[ST_STATE] == FW_BOOTING);            /* a fresh chip is booting */
    CHECK(ua_rd32(b + ST_FWID) == TEST_FW_ID);      /* the host checks the firmware it runs */
    CHECK(ua_rd32(b + ST_CRC) == 0 && ua_rd16(b + ST_TGT) == 0 && ua_rd16(b + ST_ACK) == 0);
    fw_app_report(&r.a);
    CHECK(ua_up(1, b, &n) && ua_rd16(b + ST_SEQ) == 2); /* the sequence counts up: a gap is a lost frame */
    CHECK(r.a.status_sent == 2 && r.a.status_dropped == 0);
}

static void status_the_port_refuses_is_counted_as_dropped(void) {
    ua_start(FW_RESET_POWER, false);
    r.accept = false;
    fw_app_report(&r.a);
    CHECK(r.a.status_dropped == 1 && r.a.status_sent == 0);
    r.accept = true;
    fw_app_report(&r.a);
    CHECK(r.a.status_sent == 1 && r.a.status_dropped == 1);
}


static void a_host_line_goes_to_the_esp_checksummed_and_is_answered(void) {
    uint8_t body[96];
    ua_start(FW_RESET_POWER, false);
    ua_send(10.0, body, ua_body_aux(body, 21, "ping"), false);
    CHECK(r.naux == 1 && strcmp(r.aux, "$ping*10\r\n") == 0 && r.a.ack == 21 && ua_reply_is(0, 21, true, ""));
    char longest[FW_AUX_TEXT + 1];
    memset(longest, 'x', FW_AUX_TEXT), longest[FW_AUX_TEXT] = 0;
    ua_send(10.0, body, ua_body_aux(body, 22, longest), false);       /* the longest body fits one line */
    CHECK(r.naux == 2 && strlen(r.aux) == FW_AUX_TEXT + 6 && ua_reply_is(1, 22, true, ""));
    ua_send(10.0, body, ua_body_aux(body, 23, "a$b"), false);         /* a $ would start a line inside the line */
    ua_send(10.0, body, ua_body_aux(body, 24, ""), false);
    r.aux_full = true;
    ua_send(10.0, body, ua_body_aux(body, 25, "ping"), false);
    CHECK(r.naux == 2 && r.a.ack == 25);
    CHECK(ua_reply_is(2, 23, false, "a line body is printable ASCII without $ or *") && ua_reply_is(3, 24, false, "an empty line"));
    CHECK(ua_reply_is(4, 25, false, "the ESP link's transmit buffer is full"));
    body[3] = FW_AUX_TEXT + 1;                                    /* a body longer than a line is not a frame */
    uint32_t bad = r.a.de.bad;
    memset(body + 4, 'x', FW_AUX_TEXT + 1);
    ua_send(10.0, body, 4 + FW_AUX_TEXT + 1, false);
    CHECK(r.a.de.bad == bad + 1 && r.nout == 5);
}

static void a_host_line_is_refused_where_there_is_no_esp_link(void) {
    uint8_t body[16];
    ua_start_link(FW_RESET_POWER, false, false);
    ua_send(10.0, body, ua_body_aux(body, 3, "ping"), false);
    CHECK(ua_reply_is(0, 3, false, "no ESP link on this machine"));
}

static void an_esp_line_that_is_not_a_heartbeat_goes_up_with_its_own_count(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    char line[80];
    ua_start(FW_RESET_POWER, false);
    ua_esp_line(10.0, 1);                                            /* a heartbeat: counted, not sent up */
    CHECK(r.nout == 0);
    size_t k = nmea_format(line, sizeof line, "pong 123");
    r.accept = false;                                              /* the USB refuses the first: its seq is spent, the host sees a gap */
    fw_app_aux_rx(&r.a, 10.01, (const uint8_t *)line, k, 0);
    r.accept = true;
    fw_app_aux_rx(&r.a, 10.02, (const uint8_t *)line, k, 0);
    CHECK(r.nout == 2 && ua_up(1, b, &n) && b[0] == WT_AUXLINE && ua_rd16(b + 1) == 1 && b[3] == 8 && memcmp(b + 4, "pong 123", 8) == 0);
    CHECK(!r.out[1].droppable && r.a.aux.rx.good == 3 && r.a.aux.rx.bad == 0 && r.a.aux.last_seq == 1);
}

static void a_power_command_the_core_refuses_is_answered_with_its_reason_and_acked(void) {
    uint8_t body[8], b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_power(body, 7, FW_POWER_ENABLE, 0), false);
    ua_send(1.0, body, ua_body_power(body, 8, FW_POWER_STOP, 0), false);
    ua_send(1.0, body, ua_body_power(body, 9, FW_POWER_REBOOT, 2), false);
    CHECK(r.a.powers == 3);
    CHECK(ua_reply_is(0, 7, false, "enable: not while booting"));
    CHECK(ua_reply_is(1, 8, false, "stop: not while booting"));
    CHECK(ua_up(2, b, &n) && b[0] == WT_REPLY && ua_rd16(b + RP_SEQ) == 9 && b[RP_OK] == 0);
    CHECK(strstr((const char *)(b + RP_TEXT), "reboot: not while booting") != NULL);
    fw_app_report(&r.a);
    CHECK(ua_up(3, b, &n) && ua_rd16(b + ST_ACK) == 9); /* the ack: the last command heard, refused or not */
}

static void config_with_a_duplicate_address_is_refused_and_no_crc_is_set(void) {
    uint8_t body[64], b[FW_WIRE_OUT];
    static const uint8_t dup[FW_N] = {1, 1, 3, 4, 5, 6};
    size_t n;
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_config(body, 3, dup), false);
    CHECK(r.a.configs == 1 && r.a.ack == 3);
    CHECK(ua_reply_is(0, 3, false, "config: addresses must be 1-6, each once"));
    fw_app_report(&r.a);
    CHECK(ua_up(1, b, &n) && ua_rd32(b + ST_CRC) == 0); /* the STATUS CRC stays 0 until a CONFIG is taken */
}

static void a_valid_config_is_taken_and_its_crc_reaches_status(void) {
    uint8_t body[64], b[FW_WIRE_OUT];
    static const uint8_t addr[FW_N] = {1, 2, 3, 4, 5, 6};
    size_t n;
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_config(body, 4, addr), false);
    CHECK(ua_reply_is(0, 4, true, ""));
    CHECK(r.a.configs == 1 && r.a.core.cfg_crc != 0);
    fw_app_report(&r.a);
    CHECK(ua_up(1, b, &n) && ua_rd32(b + ST_CRC) == r.a.core.cfg_crc && ua_rd16(b + ST_ACK) == 4);
}

static void origin_before_any_config_is_refused_and_acked(void) {
    uint8_t body[16];
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_origin(body, 5), false);
    CHECK(r.a.configs == 1 && r.a.ack == 5);
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    CHECK(ua_up(0, b, &n) && b[0] == WT_REPLY && ua_rd16(b + RP_SEQ) == 5 && b[RP_OK] == 0);
    CHECK(strstr((const char *)(b + RP_TEXT), "no CONFIG yet") != NULL);
}

static void a_target_while_not_on_is_counted_as_taken_and_makes_no_reply(void) {
    uint8_t body[40], b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_target(body, FW_NONE_US), false);
    ua_send(1.01, body, ua_body_target(body, 5000000), false); /* a tagged one takes the same path while not ON */
    CHECK(r.a.targets == 2 && r.a.core.state == FW_BOOTING && r.nout == 0);
    fw_app_report(&r.a);
    CHECK(ua_up(0, b, &n) && ua_rd16(b + ST_TGT) == 2); /* STATUS tgt: the TARGETs the core took */
}

/* SC3 (#1199): a MOTION is answered and acked like a power command; with no host-silence hold to end it is refused with the core's reason. One of
 * another length is no frame: dropped, unanswered */
static void a_motion_with_no_hold_to_end_is_refused_with_its_reason_and_acked(void) {
    uint8_t body[16], b[FW_WIRE_OUT];
    size_t n;
    ua_start(FW_RESET_POWER, false);
    ua_send(1.0, body, ua_body_motion(body, 11, 0x01020304u), false);
    CHECK(r.nout == 1 && ua_reply_is(0, 11, false, "motion: no host-silence hold to end"));
    ua_send(1.1, body, ua_body_motion(body, 12, 1) - 1, false); /* one byte short */
    CHECK(r.nout == 1 && r.a.bad_frames == 1);
    fw_app_report(&r.a);
    CHECK(ua_up(1, b, &n) && ua_rd16(b + ST_ACK) == 11);
}

static void frames_in_one_read_each_get_their_own_reply_in_order(void) {
    uint8_t body[64], stream[128];
    size_t n = 0, k;
    ua_start(FW_RESET_POWER, false);
    k = ua_host_frame(stream, body, ua_body_power(body, 11, FW_POWER_STOP, 0), false);
    n += k;
    k = ua_host_frame(stream + n, body, ua_body_origin(body, 12), false);
    n += k;
    fw_app_rx(&r.a, 1.0, stream, n);
    CHECK(r.nout == 2 && ua_reply_is(0, 11, false, "stop: not while booting") && ua_reply_is(1, 12, false, "config: origin: no CONFIG yet"));
}

static void a_frame_split_across_reads_is_joined_when_the_reads_are_close(void) {
    uint8_t body[16], f[64];
    ua_start(FW_RESET_POWER, false);
    size_t k = ua_host_frame(f, body, ua_body_origin(body, 21), false);
    fw_app_rx(&r.a, 1.00, f, 5);
    fw_app_rx(&r.a, 1.01, f + 5, k - 5); /* 10 ms later: the same session */
    CHECK(r.a.configs == 1 && r.a.bad_frames == 0 && r.nout == 1);
    CHECK(ua_reply_is(0, 21, false, "config: origin: no CONFIG yet"));
}

static void a_partial_frame_of_a_closed_session_is_dropped_so_the_next_command_survives(void) {
    uint8_t body[16], f[64];
    ua_start(FW_RESET_POWER, false);
    size_t k = ua_host_frame(f, body, ua_body_origin(body, 22), false);
    fw_app_rx(&r.a, 1.00, f, 5);          /* the first bytes of a frame, then the session closes */
    k = ua_host_frame(f, body, ua_body_origin(body, 23), false);
    fw_app_rx(&r.a, 1.20, f, k);          /* the next session's whole command, 200 ms later */
    CHECK(r.a.bad_frames == 1 && r.a.configs == 1);
    CHECK(r.nout == 1 && ua_reply_is(0, 23, false, "config: origin: no CONFIG yet"));
}


void ut_app(void) {
    a_motion_with_no_hold_to_end_is_refused_with_its_reason_and_acked();
    a_non_power_reset_is_said_on_the_console_and_a_power_up_is_not();
    status_carries_the_identity_and_the_state_of_the_chip();
    status_the_port_refuses_is_counted_as_dropped();
    ut_app_health();
    a_host_line_goes_to_the_esp_checksummed_and_is_answered();
    a_host_line_is_refused_where_there_is_no_esp_link();
    an_esp_line_that_is_not_a_heartbeat_goes_up_with_its_own_count();
    a_power_command_the_core_refuses_is_answered_with_its_reason_and_acked();
    config_with_a_duplicate_address_is_refused_and_no_crc_is_set();
    a_valid_config_is_taken_and_its_crc_reaches_status();
    origin_before_any_config_is_refused_and_acked();
    a_target_while_not_on_is_counted_as_taken_and_makes_no_reply();
    frames_in_one_read_each_get_their_own_reply_in_order();
    a_frame_split_across_reads_is_joined_when_the_reads_are_close();
    a_partial_frame_of_a_closed_session_is_dropped_so_the_next_command_survives();
}
#else
UT_NOT_RUN(ut_app, "six legs (the Stewart's numbers)")
#endif
