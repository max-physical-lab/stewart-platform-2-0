/* Host test of firmware/esp32c3-link/src/otaline.h: make -C firmware/esp32c3-link test */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../src/otaline.h"

int main(void) {
    uint8_t b[64];
    uint32_t off = 0;
    /* RFC 4648 test vectors */
    assert(ota_b64_decode("Zm9vYmFy", 8, b, sizeof b) == 6 && memcmp(b, "foobar", 6) == 0);
    assert(ota_b64_decode("Zm9vYg==", 8, b, sizeof b) == 4 && memcmp(b, "foob", 4) == 0);
    assert(ota_b64_decode("Zm9vYmE=", 8, b, sizeof b) == 5 && memcmp(b, "fooba", 5) == 0);
    assert(ota_b64_decode("Zg==", 4, b, sizeof b) == 1 && b[0] == 'f');
    /* bad: length, character, a `=` not at the end, too small a buffer */
    assert(ota_b64_decode("Zm9", 3, b, sizeof b) == -1);
    assert(ota_b64_decode("Zm$v", 4, b, sizeof b) == -1);
    assert(ota_b64_decode("Zg==Zg==", 8, b, sizeof b) == -1);
    assert(ota_b64_decode("Z=9v", 4, b, sizeof b) == -1);
    assert(ota_b64_decode("Zm9vYmFy", 8, b, 5) == -1);
    /* a data line: offset hex, then the bytes (a full line: 39 bytes in 52 characters, a body of 59) */
    assert(ota_data_line("D00a1f0Zm9vYmFy", &off, b, sizeof b) == 6 && off == 0xa1f0 && memcmp(b, "foobar", 6) == 0);
    char full[80] = "D000000";
    memset(full + 7, 'A', 52);
    full[59] = 0;
    assert(strlen(full) == 59 && ota_data_line(full, &off, b, sizeof b) == OTA_LINE_BYTES && off == 0);
    assert(ota_data_line("D00000", &off, b, sizeof b) == -1);       /* short offset */
    assert(ota_data_line("D000000", &off, b, sizeof b) == -1);      /* no data */
    assert(ota_data_line("Dx00000Zm9v", &off, b, sizeof b) == -1);  /* not hex */
    assert(ota_data_line("ping", &off, b, sizeof b) == -1);
    puts("otaline: ok");
    return 0;
}
