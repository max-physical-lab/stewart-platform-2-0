// Firmware update of the ESP32-C3 over the G474 link (the host's end: host/machine/espflash.py), into the other app slot of the default
// partition table (app0/app1, 1.25 MB each), and the rollback guard: an image that came this way runs on probation until the host
// confirms it (`ota confirm`, which it sends only after it has heard the new image answer through the G474); an image not confirmed
// within CONFIRM_MS, or one that resets first, is marked bad and the bootloader starts the one before (CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE).
#pragma once
#include <stddef.h>
#include <stdint.h>

void ota_begin();  // at boot: is this image on probation?
// an `ota …` or `info` command, or a data line (otaline.h): true if it was one (its answer in out, cap bytes)
bool ota_command(const char *c, char *out, size_t cap);
void ota_poll(uint32_t now_ms);  // the probation's deadline
bool ota_busy();                 // an update is being received
