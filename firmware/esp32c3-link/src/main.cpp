// The ESP32-C3 end of the G474 link (platformio.ini): send `$ESP,<seq>,<up_ms>*HH` every 20 ms on Serial1, read the G474's
// `$G474,<seq>*HH` lines, blink the LED on each, and print the counts once a second on the USB serial.
#include <Arduino.h>

#include "nmea_line.h"

static const int PIN_RX = 4, PIN_TX = 10, PIN_LED = 8;  // LED: SuperMini GPIO8, active low
static const uint32_t TX_MS = 20, REPORT_MS = 1000, BLINK_MS = 30;

static nmea_rx rx;
static uint32_t seq, g474_seq, last_tx, last_report, blink_until;
static bool g474_seen;

void setup() {
    Serial.begin(115200);
    Serial1.begin(115200, SERIAL_8N1, PIN_RX, PIN_TX);
    pinMode(PIN_LED, OUTPUT);
    digitalWrite(PIN_LED, HIGH);
}

void loop() {
    uint32_t now = millis();
    if (now - last_tx >= TX_MS) {
        last_tx = now;
        char body[40], line[NMEA_MAX + 4];
        snprintf(body, sizeof body, "ESP,%lu,%lu", (unsigned long)seq++, (unsigned long)now);
        size_t n = nmea_format(line, sizeof line, body);
        if (n) Serial1.write((const uint8_t *)line, n);
    }
    while (Serial1.available()) {
        unsigned long s;
        if (nmea_feed(&rx, (char)Serial1.read()) && sscanf(rx.buf, "G474,%lu", &s) == 1) {
            g474_seq = s, g474_seen = true;
            digitalWrite(PIN_LED, LOW);
            blink_until = now + BLINK_MS;
        }
    }
    if ((int32_t)(now - blink_until) >= 0) digitalWrite(PIN_LED, HIGH);
    if (now - last_report >= REPORT_MS) {
        last_report = now;
        if (g474_seen) Serial.printf("tx=%lu rx_good=%lu rx_bad=%lu g474_seq=%lu\n", (unsigned long)seq, (unsigned long)rx.good, (unsigned long)rx.bad, (unsigned long)g474_seq);
        else Serial.printf("tx=%lu rx_good=%lu rx_bad=%lu g474_seq=-\n", (unsigned long)seq, (unsigned long)rx.good, (unsigned long)rx.bad);
    }
}
