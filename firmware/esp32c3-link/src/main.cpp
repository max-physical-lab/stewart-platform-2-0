// The ESP32-C3 end of the G474 link (platformio.ini): send `$ESP,<seq>,<up_ms>*HH` on Serial1 (every 20 ms by default), read the
// G474's `$G474,<seq>*HH` lines, blink the LED on each, and print the counts once a second on the USB serial.
//
// Link tests, typed on the USB serial (one command per line; the defaults come back at reset):
//   rate <hz>    lines per second; 0 = back to back (as fast as the UART takes them)
//   pad <n>      n filler characters in each line (`$ESP,<seq>,<up_ms>,<pad>*HH`), up to what fits NMEA_MAX
//   baud <b>     Serial1's baud (both ends must agree: the G474's is BOARD_AUX_BAUD)
// The report line adds tx_bytes, so a test reads the offered load beside what the G474 counts (HEALTH aux).
#include <Arduino.h>

#include "nmea_line.h"

static const int PIN_RX = 4, PIN_TX = 10, PIN_LED = 8;  // LED: SuperMini GPIO8, active low
static const uint32_t REPORT_MS = 1000, BLINK_MS = 30;

static nmea_rx rx;
static uint32_t seq, g474_seq, last_tx_us, last_report, blink_until, tx_bytes;
static bool g474_seen;
static uint32_t rate_hz = 50, pad = 0, baud = 1000000;  // = the G474 BOARD_AUX_BAUD (firmware/g474/include/board.h)
static char cmd[40];
static size_t cmd_n;

static void command(const char *c) {
    unsigned long v;
    if (sscanf(c, "rate %lu", &v) == 1) rate_hz = v;
    else if (sscanf(c, "pad %lu", &v) == 1) pad = v > NMEA_MAX ? NMEA_MAX : v;
    else if (sscanf(c, "baud %lu", &v) == 1 && v >= 1200) {
        baud = v;
        Serial1.updateBaudRate(baud);
    } else {
        Serial.printf("? %s (rate <hz>|pad <n>|baud <b>)\n", c);
        return;
    }
    Serial.printf("ok rate=%lu pad=%lu baud=%lu\n", (unsigned long)rate_hz, (unsigned long)pad, (unsigned long)baud);
}

static void send_line(uint32_t now) {
    char body[NMEA_MAX + 1], line[NMEA_MAX + 8];
    int n = snprintf(body, sizeof body, "ESP,%lu,%lu", (unsigned long)seq, (unsigned long)now);
    if (pad && n > 0 && (size_t)n < sizeof body - 2) {
        body[n++] = ',';
        for (uint32_t i = 0; i < pad && (size_t)n < sizeof body - 1; i++) body[n++] = 'x';
        body[n] = 0;
    }
    size_t ln = nmea_format(line, sizeof line, body);
    if (!ln) return;  // (a pad too long for NMEA_MAX: nothing sent)
    seq++;
    tx_bytes += ln;
    Serial1.write((const uint8_t *)line, ln);
}

void setup() {
    Serial.begin(115200);
    Serial1.setTxBufferSize(1024);
    Serial1.begin(baud, SERIAL_8N1, PIN_RX, PIN_TX);
    pinMode(PIN_LED, OUTPUT);
    digitalWrite(PIN_LED, HIGH);
}

void loop() {
    uint32_t now = millis(), us = micros();
    if (rate_hz == 0) {
        // back to back: top the TX buffer up, a few lines a pass (a full buffer blocks write, and availableForWrite may not show it:
        // bench 2026-12-04, an unbounded fill never left this loop and the reports stopped)
        for (int i = 0; i < 4 && Serial1.availableForWrite() > NMEA_MAX + 8; i++) send_line(now);
    } else if (us - last_tx_us >= 1000000UL / rate_hz) {
        last_tx_us += 1000000UL / rate_hz;
        if (us - last_tx_us > 1000000UL) last_tx_us = us;  // (after a rate change: no burst to catch up)
        send_line(now);
    }
    while (Serial1.available()) {
        unsigned long s;
        if (nmea_feed(&rx, (char)Serial1.read()) && sscanf(rx.buf, "G474,%lu", &s) == 1) {
            g474_seq = s, g474_seen = true;
            digitalWrite(PIN_LED, LOW);
            blink_until = now + BLINK_MS;
        }
    }
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            if (cmd_n) cmd[cmd_n] = 0, command(cmd);
            cmd_n = 0;
        } else if (cmd_n < sizeof cmd - 1) {
            cmd[cmd_n++] = c;
        }
    }
    if ((int32_t)(now - blink_until) >= 0) digitalWrite(PIN_LED, HIGH);
    if (now - last_report >= REPORT_MS) {
        last_report = now;
        char g[16] = "-";
        if (g474_seen) snprintf(g, sizeof g, "%lu", (unsigned long)g474_seq);
        Serial.printf("tx=%lu tx_bytes=%lu rx_good=%lu rx_bad=%lu g474_seq=%s\n", (unsigned long)seq, (unsigned long)tx_bytes,
                      (unsigned long)rx.good, (unsigned long)rx.bad, g);
    }
}
