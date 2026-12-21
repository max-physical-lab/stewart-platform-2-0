/* The firmware-update command and probation decisions of the ESP32-C3 link (src/ota.cpp; the host's end:
 * host/machine/espota.py): which command a line is, whether an image may begin, where a data line belongs, and when the
 * updated image is confirmed or rolled back. Plain C99 (no Arduino): host-tested by
 * firmware/esp32c3-link/test/test_otacmd.c. The device code owns the flash operations; this header owns the decisions
 * and the state they move. */
#ifndef OTACMD_H
#define OTACMD_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    bool active;     /* an update is being received */
    bool probation;  /* this image runs unconfirmed: its deadline, or a reset, rolls it back */
    uint32_t want;   /* image bytes expected */
    uint32_t got;    /* image bytes written so far */
} otacmd_t;

typedef enum { OTA_NONE = 0, OTA_DATA, OTA_BEGIN, OTA_END, OTA_ABORT, OTA_CONFIRM, OTA_STATUS, OTA_INFO } ota_kind_t;
typedef enum { OTA_DATA_NO_UPDATE = 0, OTA_DATA_RESYNC, OTA_DATA_WRITE } ota_data_t;
typedef enum { OTA_END_NOT_ACTIVE = 0, OTA_END_INCOMPLETE, OTA_END_CALL_END } ota_end_t;

/* `ota begin <size> <md5>`: the size and the 32 lowercase hex digits of the image MD5, or false if the line is not that */
static inline bool ota_parse_begin(const char *c, unsigned long *size, char md5[33]) {
    unsigned long sz;
    char m[33];
    if (sscanf(c, "ota begin %lu %32[0-9a-f]", &sz, m) != 2 || strlen(m) != 32) return false;
    *size = sz;
    strcpy(md5, m);
    return true;
}

/* which command a line is (a data line is any line whose first character is `D`, as the device dispatches it) */
static inline ota_kind_t ota_classify(const char *c) {
    unsigned long size;
    char md5[33];
    if (c[0] == 'D') return OTA_DATA;
    if (ota_parse_begin(c, &size, md5)) return OTA_BEGIN;
    if (strcmp(c, "ota end") == 0) return OTA_END;
    if (strcmp(c, "ota abort") == 0) return OTA_ABORT;
    if (strcmp(c, "ota confirm") == 0) return OTA_CONFIRM;
    if (strcmp(c, "ota status") == 0) return OTA_STATUS;
    if (strcmp(c, "info") == 0) return OTA_INFO;
    return OTA_NONE;
}

/* an image on probation at boot: the state read succeeded and the image is pending verify */
static inline bool ota_boot_probation(bool state_ok, bool pending_verify) { return state_ok && pending_verify; }

/* the probation deadline reached: roll back iff still on probation */
static inline bool ota_should_rollback(bool probation) { return probation; }

static inline bool ota_was_active(const otacmd_t *st) { return st->active; }
static inline void ota_clear_active(otacmd_t *st) { st->active = false; }
static inline bool ota_was_probation(const otacmd_t *st) { return st->probation; }
static inline void ota_clear_probation(otacmd_t *st) { st->probation = false; }

/* a begun image's size fits the update slot: there is a slot, the size is not 0 and not past its end */
static inline bool ota_begin_size_ok(bool has_slot, unsigned long slot_size, unsigned long size) {
    return has_slot && size != 0 && size <= slot_size;
}

/* the update begun: receiving, with nothing written yet */
static inline void ota_begin_apply(otacmd_t *st, unsigned long size) { st->active = true, st->want = (uint32_t)size, st->got = 0; }

/* a data line's place (`n` bytes at `off`, from ota_data_line): no update begun; out of place (a cut or lost line, an offset that
 * is not where the update is, or past the image's end: the answer is where the update is); or to write */
static inline ota_data_t ota_data_decide(const otacmd_t *st, int n, uint32_t off) {
    if (!st->active) return OTA_DATA_NO_UPDATE;
    if (n < 0 || off != st->got) return OTA_DATA_RESYNC;
    return st->got + (uint32_t)n > st->want ? OTA_DATA_RESYNC : OTA_DATA_WRITE;
}

static inline void ota_data_written(otacmd_t *st, int n) { st->got += (uint32_t)n; }
static inline void ota_data_write_failed(otacmd_t *st) { st->active = false; }

/* `ota end`: nothing begun, the image is short, or the begun image is complete and may be finished by the device */
static inline ota_end_t ota_end_decide(const otacmd_t *st) {
    if (!st->active) return OTA_END_NOT_ACTIVE;
    return st->got != st->want ? OTA_END_INCOMPLETE : OTA_END_CALL_END;
}

/* after `ota end` was answered: a complete update is no longer active; a short one stays begun */
static inline void ota_end_apply(otacmd_t *st) {
    if (st->active && st->got == st->want) st->active = false;
}

#endif
