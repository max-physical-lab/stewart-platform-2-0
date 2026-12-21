// src/ota.h. Update (Arduino's esp_ota wrapper) checks the image's MD5 and that it is an image at its end; the bootloader checks its
// SHA-256 before it runs it.
#include "ota.h"

#include <Arduino.h>
#include <Update.h>
#include <esp_ota_ops.h>
#include <esp_timer.h>

#include "otacmd.h"
#include "otaline.h"

static const uint32_t CONFIRM_MS = 60000;  // ms the host has to confirm a new image (it reboots it and asks `info` within ~2 s)
static otacmd_t ota_st;

// Arduino marks a new image good at start unless this says it will (cores/esp32/esp32-hal-misc.c): the host's `ota confirm` does
extern "C" bool verifyRollbackLater() { return true; }

static const char *slot() { return esp_ota_get_running_partition()->label; }

static void deadline(void *) {
    if (ota_should_rollback(ota_st.probation)) esp_ota_mark_app_invalid_rollback_and_reboot();  // (does not return)
}

void ota_begin() {
    esp_ota_img_states_t state;
    bool ok = esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK;
    ota_st.probation = ota_boot_probation(ok, ok && state == ESP_OTA_IMG_PENDING_VERIFY);
    if (!ota_st.probation) return;
    // on the esp_timer task, not the loop: an image whose setup or loop hangs (the loop watchdog starts after setup) still rolls back
    esp_timer_create_args_t a = {};
    a.callback = deadline;
    a.name = "ota_probation";
    esp_timer_handle_t t;
    if (esp_timer_create(&a, &t) != ESP_OK || esp_timer_start_once(t, (uint64_t)CONFIRM_MS * 1000ULL) != ESP_OK) deadline(nullptr);
}

bool ota_busy() { return ota_st.active; }

static void data(const char *c, char *out, size_t cap) {
    uint8_t b[OTA_LINE_BYTES];
    uint32_t off = 0;
    int n = ota_data_line(c, &off, b, sizeof b);
    switch (ota_data_decide(&ota_st, n, off)) {
        case OTA_DATA_NO_UPDATE:
            snprintf(out, cap, "ota err no update begun");
            break;
        case OTA_DATA_RESYNC:  // a line cut, lost or out of order: say where we are; the host goes back there
            snprintf(out, cap, "K%06lx", (unsigned long)ota_st.got);
            break;
        default:  // OTA_DATA_WRITE
            if (Update.write(b, (size_t)n) != (size_t)n) {
                snprintf(out, cap, "ota err write: %.40s", Update.errorString());
                Update.abort();
                ota_data_write_failed(&ota_st);
            } else {
                ota_data_written(&ota_st, n);
                snprintf(out, cap, "K%06lx", (unsigned long)ota_st.got);
            }
            break;
    }
}

bool ota_command(const char *c, char *out, size_t cap) {
    unsigned long size;
    char md5[33];
    switch (ota_classify(c)) {
        case OTA_DATA:
            data(c, out, cap);
            break;
        case OTA_BEGIN: {
            ota_parse_begin(c, &size, md5);  // (ota_classify already matched it)
            if (ota_was_active(&ota_st)) Update.abort();
            ota_clear_active(&ota_st);
            const esp_partition_t *to = esp_ota_get_next_update_partition(NULL);
            if (!ota_begin_size_ok(to != NULL, to ? (unsigned long)to->size : 0, size)) {
                snprintf(out, cap, "ota err size %lu: the slot holds %lu", size, to ? (unsigned long)to->size : 0UL);
            } else if (!Update.begin(size, U_FLASH) || !Update.setMD5(md5)) {
                snprintf(out, cap, "ota err begin: %.40s", Update.errorString());
                Update.abort();
            } else {
                ota_begin_apply(&ota_st, size);
                snprintf(out, cap, "ota ready %lu to %s", size, to->label);
            }
            break;
        }
        case OTA_END: {
            ota_end_t e = ota_end_decide(&ota_st);
            if (e == OTA_END_NOT_ACTIVE) {
                snprintf(out, cap, "ota err no update begun");
            } else if (e == OTA_END_INCOMPLETE) {
                snprintf(out, cap, "ota err got %lu of %lu", (unsigned long)ota_st.got, (unsigned long)ota_st.want);
            } else if (!Update.end()) {
                snprintf(out, cap, "ota err end: %.40s", Update.errorString());  // (MD5, image check; the boot slot set)
            } else {
                snprintf(out, cap, "ota done (reboot to run it)");
            }
            ota_end_apply(&ota_st);
            break;
        }
        case OTA_ABORT:
            if (ota_was_active(&ota_st)) Update.abort();
            ota_clear_active(&ota_st);
            snprintf(out, cap, "ota aborted");
            break;
        case OTA_CONFIRM: {
            bool was = ota_was_probation(&ota_st);
            if (was) esp_ota_mark_app_valid_cancel_rollback();
            ota_clear_probation(&ota_st);
            snprintf(out, cap, was ? "ota confirmed %s" : "ota nothing to confirm (%s)", slot());
            break;
        }
        case OTA_STATUS:
            snprintf(out, cap, "ota active=%d got=%lu of %lu probation=%d", ota_st.active, (unsigned long)ota_st.got,
                     (unsigned long)ota_st.want, ota_st.probation);
            break;
        case OTA_INFO: {
            char elf[9] = "?";
            esp_ota_get_app_elf_sha256(elf, sizeof elf);
            snprintf(out, cap, "info elf=%s slot=%s probation=%d reset=%d up=%lu", elf, slot(), ota_st.probation,
                     (int)esp_reset_reason(), (unsigned long)millis());
            break;
        }
        default:  // OTA_NONE
            return false;
    }
    return true;
}
