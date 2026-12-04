// src/ota.h. Update (Arduino's esp_ota wrapper) checks the image's MD5 and that it is an image at its end; the bootloader checks its
// SHA-256 before it runs it.
#include "ota.h"

#include <Arduino.h>
#include <Update.h>
#include <esp_ota_ops.h>
#include <esp_timer.h>

#include "otaline.h"

static const uint32_t CONFIRM_MS = 60000;  // ms the host has to confirm a new image (it reboots it and asks `info` within ~2 s)
static bool active, probation;
static uint32_t want, got;

// Arduino marks a new image good at start unless this says it will (cores/esp32/esp32-hal-misc.c): the host's `ota confirm` does
extern "C" bool verifyRollbackLater() { return true; }

static const char *slot() { return esp_ota_get_running_partition()->label; }

static void deadline(void *) {
    if (probation) esp_ota_mark_app_invalid_rollback_and_reboot();  // (does not return)
}

void ota_begin() {
    esp_ota_img_states_t st;
    probation = esp_ota_get_state_partition(esp_ota_get_running_partition(), &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY;
    if (!probation) return;
    // on the esp_timer task, not the loop: an image whose setup or loop hangs (the loop watchdog starts after setup) still rolls back
    esp_timer_create_args_t a = {};
    a.callback = deadline;
    a.name = "ota_probation";
    esp_timer_handle_t t;
    if (esp_timer_create(&a, &t) != ESP_OK || esp_timer_start_once(t, (uint64_t)CONFIRM_MS * 1000ULL) != ESP_OK) deadline(nullptr);
}

bool ota_busy() { return active; }

static void data(const char *c, char *out, size_t cap) {
    uint8_t b[OTA_LINE_BYTES];
    uint32_t off;
    int n = ota_data_line(c, &off, b, sizeof b);
    if (!active || n < 0) {
        snprintf(out, cap, "ota err %s", active ? "bad data line" : "no update begun");
    } else if (off != got || got + (uint32_t)n > want) {  // a line lost or out of order: say where we are; the host goes back there
        snprintf(out, cap, "K%06lx", (unsigned long)got);
    } else if (Update.write(b, (size_t)n) != (size_t)n) {
        snprintf(out, cap, "ota err write: %.40s", Update.errorString());
        Update.abort();
        active = false;
    } else {
        got += (uint32_t)n;
        snprintf(out, cap, "K%06lx", (unsigned long)got);
    }
}

bool ota_command(const char *c, char *out, size_t cap) {
    unsigned long size;
    char md5[33];
    if (c[0] == 'D') {
        data(c, out, cap);
    } else if (sscanf(c, "ota begin %lu %32[0-9a-f]", &size, md5) == 2 && strlen(md5) == 32) {
        if (active) Update.abort();
        active = false;
        const esp_partition_t *to = esp_ota_get_next_update_partition(NULL);
        if (!to || size == 0 || size > to->size) {
            snprintf(out, cap, "ota err size %lu: the slot holds %lu", size, to ? (unsigned long)to->size : 0UL);
        } else if (!Update.begin(size, U_FLASH) || !Update.setMD5(md5)) {
            snprintf(out, cap, "ota err begin: %.40s", Update.errorString());
            Update.abort();
        } else {
            active = true, want = (uint32_t)size, got = 0;
            snprintf(out, cap, "ota ready %lu to %s", size, to->label);
        }
    } else if (strcmp(c, "ota end") == 0) {
        if (!active) snprintf(out, cap, "ota err no update begun");
        else if (got != want) snprintf(out, cap, "ota err got %lu of %lu", (unsigned long)got, (unsigned long)want);
        else if (!Update.end()) snprintf(out, cap, "ota err end: %.40s", Update.errorString());  // (MD5, image check; the boot slot set)
        else snprintf(out, cap, "ota done (reboot to run it)");
        if (active && got == want) active = false;
    } else if (strcmp(c, "ota abort") == 0) {
        if (active) Update.abort();
        active = false;
        snprintf(out, cap, "ota aborted");
    } else if (strcmp(c, "ota confirm") == 0) {
        bool was = probation;
        if (was) esp_ota_mark_app_valid_cancel_rollback();
        probation = false;
        snprintf(out, cap, was ? "ota confirmed %s" : "ota nothing to confirm (%s)", slot());
    } else if (strcmp(c, "ota status") == 0) {
        snprintf(out, cap, "ota active=%d got=%lu of %lu probation=%d", active, (unsigned long)got, (unsigned long)want, probation);
    } else if (strcmp(c, "info") == 0) {
        char elf[9] = "?";
        esp_ota_get_app_elf_sha256(elf, sizeof elf);
        snprintf(out, cap, "info elf=%s slot=%s probation=%d reset=%d up=%lu", elf, slot(), probation, (int)esp_reset_reason(),
                 (unsigned long)millis());
    } else {
        return false;
    }
    return true;
}
