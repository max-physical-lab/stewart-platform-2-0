/* Host test of firmware/esp32c3-link/src/otacmd.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../src/otacmd.h"

#define MD5 "0123456789abcdef0123456789abcdef"

static void begin_line(char *out, size_t cap, const char *size) { snprintf(out, cap, "ota begin %s %s", size, MD5); }

int main(void) {
    char line[96], md5[33];
    unsigned long size = 0;
    otacmd_t st = {false, false, 0, 0};

    /* probation at boot: only a read state that is pending verify; the deadline rolls back iff still on probation */
    assert(ota_boot_probation(true, true));
    assert(!ota_boot_probation(true, false));
    assert(!ota_boot_probation(false, true));
    assert(!ota_boot_probation(false, false));
    assert(ota_should_rollback(true));
    assert(!ota_should_rollback(false));

    /* classification: a data line is any line starting with `D` (its contents are otaline.h's problem) */
    assert(ota_classify("D000000Zm9v") == OTA_DATA);
    assert(ota_classify("D") == OTA_DATA);
    assert(ota_classify("Ding") == OTA_DATA);
    assert(ota_classify("ota end") == OTA_END);
    assert(ota_classify("ota abort") == OTA_ABORT);
    assert(ota_classify("ota confirm") == OTA_CONFIRM);
    assert(ota_classify("ota status") == OTA_STATUS);
    assert(ota_classify("info") == OTA_INFO);
    /* malformed and near-miss commands are none of them (the caller answers `? <line>`) */
    assert(ota_classify("") == OTA_NONE);
    assert(ota_classify("ota") == OTA_NONE);
    assert(ota_classify("ota end ") == OTA_NONE);
    assert(ota_classify("ota ends") == OTA_NONE);
    assert(ota_classify("ota confirmx") == OTA_NONE);
    assert(ota_classify("OTA END") == OTA_NONE);
    assert(ota_classify("info ") == OTA_NONE);
    assert(ota_classify("ping") == OTA_NONE);
    assert(ota_classify("status") == OTA_NONE);

    /* `ota begin`: size and the 32 lowercase hex digits; anything else is not a begin */
    begin_line(line, sizeof line, "1310720");
    assert(ota_classify(line) == OTA_BEGIN);
    assert(ota_parse_begin(line, &size, md5) && size == 1310720 && strcmp(md5, MD5) == 0);
    assert(ota_classify("ota begin 1310720") == OTA_NONE);                                            /* no MD5 */
    assert(ota_parse_begin("ota begin 1310720", &size, md5) == false);
    assert(ota_classify("ota begin 1310720 0123456789abcdef0123456789abcde") == OTA_NONE);            /* 31 digits */
    assert(ota_classify("ota begin 1310720 0123456789ABCDEF0123456789abcdef") == OTA_NONE);           /* uppercase */
    assert(ota_classify("ota begin 1310720 0123456789abcdef0123456789abcdeg") == OTA_NONE);           /* not hex */
    assert(ota_classify("ota begin abc " MD5) == OTA_NONE);                                           /* no size */
    assert(ota_classify("ota begin") == OTA_NONE);
    assert(ota_classify("ota beginn 5 " MD5) == OTA_NONE);
    /* size 0 parses as a begin; refusing it is the slot check's job, below */
    begin_line(line, sizeof line, "0");
    assert(ota_classify(line) == OTA_BEGIN && ota_parse_begin(line, &size, md5) && size == 0);
    /* junk after the 32 digits is ignored, as sscanf ignores it (pinned: the host sends none) */
    snprintf(line, sizeof line, "ota begin 99 %sextra", MD5);
    assert(ota_parse_begin(line, &size, md5) && size == 99 && strcmp(md5, MD5) == 0);

    /* the slot check: a slot, a nonzero size, and the size not past the slot's end */
    assert(ota_begin_size_ok(true, 1310720, 1310720));
    assert(ota_begin_size_ok(true, 1310720, 1));
    assert(!ota_begin_size_ok(true, 1310720, 1310721));
    assert(!ota_begin_size_ok(true, 1310720, 0));
    assert(!ota_begin_size_ok(false, 1310720, 100));
    assert(!ota_begin_size_ok(false, 0, 0));

    /* data lines: no update begun is its own answer, whatever the line holds */
    st = (otacmd_t){false, true, 100, 40};
    assert(ota_data_decide(&st, 39, 40) == OTA_DATA_NO_UPDATE);
    assert(ota_data_decide(&st, -1, 0) == OTA_DATA_NO_UPDATE);
    /* begun: a cut line, a wrong offset or a line past the image's end resyncs at `got` (nothing is written) */
    st.active = true;
    assert(ota_data_decide(&st, -1, 40) == OTA_DATA_RESYNC);
    assert(ota_data_decide(&st, -1, 999) == OTA_DATA_RESYNC);
    assert(ota_data_decide(&st, 39, 39) == OTA_DATA_RESYNC);   /* behind */
    assert(ota_data_decide(&st, 39, 41) == OTA_DATA_RESYNC);   /* ahead */
    assert(ota_data_decide(&st, 61, 40) == OTA_DATA_RESYNC);   /* 40 + 61 > 100 */
    assert(ota_data_decide(&st, 60, 40) == OTA_DATA_WRITE);    /* exactly to the end */
    assert(ota_data_decide(&st, 39, 40) == OTA_DATA_WRITE);
    assert(st.got == 40 && st.want == 100 && st.active && st.probation);  /* deciding writes nothing */
    ota_data_written(&st, 39);
    assert(st.got == 79);
    ota_data_written(&st, 21);
    assert(st.got == 100 && ota_data_decide(&st, 1, 100) == OTA_DATA_RESYNC);  /* full: one more byte is past it */
    /* a failed write ends the update, keeping the counts the status line reports */
    ota_data_write_failed(&st);
    assert(!st.active && st.got == 100 && st.want == 100 && st.probation);

    /* `ota end`: nothing begun, short (stays begun), or complete (the device finishes it, then it is no longer active) */
    st = (otacmd_t){false, false, 100, 100};
    assert(ota_end_decide(&st) == OTA_END_NOT_ACTIVE);
    ota_end_apply(&st);
    assert(!st.active);
    st = (otacmd_t){true, false, 100, 99};
    assert(ota_end_decide(&st) == OTA_END_INCOMPLETE);
    ota_end_apply(&st);
    assert(st.active);  /* short: still begun, the host may resend the rest */
    st.got = 101;
    assert(ota_end_decide(&st) == OTA_END_INCOMPLETE);
    ota_end_apply(&st);
    assert(st.active);  /* past the end is not complete either */
    st.got = 100;
    assert(ota_end_decide(&st) == OTA_END_CALL_END);
    ota_end_apply(&st);
    assert(!st.active && st.got == 100 && st.want == 100);

    /* confirm, read exactly as the device reads it: was on probation (it marks the image valid), then no longer */
    st = (otacmd_t){true, true, 100, 100};
    assert(ota_was_probation(&st));
    ota_clear_probation(&st);
    assert(!st.probation && st.active && st.got == 100);  /* only probation moved */
    assert(!ota_was_probation(&st));                      /* a second confirm has nothing to confirm */
    ota_clear_probation(&st);
    assert(!st.probation);
    /* abort, read the same way */
    assert(ota_was_active(&st));
    ota_clear_active(&st);
    assert(!st.active && !st.probation && st.got == 100 && st.want == 100);
    assert(!ota_was_active(&st));

    /* a whole update in device order: probation at boot, an unconfirmed deadline, then a confirmed one */
    st = (otacmd_t){false, false, 0, 0};
    st.probation = ota_boot_probation(true, true);
    assert(ota_should_rollback(st.probation));  /* never confirmed: rolls back at the deadline */
    assert(ota_was_probation(&st));
    ota_clear_probation(&st);                   /* the host confirms it */
    assert(!ota_should_rollback(st.probation));
    /* begin (a previous update is aborted and cleared first), receive in order, end complete */
    st.active = true, st.want = 7, st.got = 5;
    assert(ota_was_active(&st));
    ota_clear_active(&st);
    assert(ota_begin_size_ok(true, 1310720, 100));
    ota_begin_apply(&st, 100);
    assert(st.active && st.want == 100 && st.got == 0);
    assert(ota_data_decide(&st, 39, 0) == OTA_DATA_WRITE);
    ota_data_written(&st, 39);
    assert(ota_data_decide(&st, 39, 0) == OTA_DATA_RESYNC);  /* a resent first line: resync at 39, no double write */
    assert(ota_data_decide(&st, 39, 39) == OTA_DATA_WRITE);
    ota_data_written(&st, 39);
    assert(ota_data_decide(&st, 22, 78) == OTA_DATA_WRITE);
    ota_data_written(&st, 22);
    assert(st.got == 100 && ota_end_decide(&st) == OTA_END_CALL_END);
    ota_end_apply(&st);
    assert(!st.active);
    assert(ota_data_decide(&st, 1, 100) == OTA_DATA_NO_UPDATE);  /* after the end, data begins nothing */
    assert(ota_end_decide(&st) == OTA_END_NOT_ACTIVE);
    puts("otacmd: ok");
    return 0;
}
