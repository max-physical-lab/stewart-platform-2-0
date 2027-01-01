/* The USB link's CDC interface (a virtual COM port, host/link/wire.py's frames over it): bytes from the PC go to the core in
 * the USB interrupt; bytes to the PC go out one transfer at a time. A STATUS (droppable) is queued only when it leaves in the
 * next transfer and no other STATUS waits for one: it is at most one transfer late and never queues behind a STATUS (one
 * stale by a tick is worth nothing). Until 12-04 it was dropped whenever anything was in flight: the ESP's 1 kHz lines
 * (AUXLINE) kept a transfer in flight often enough that the host missed 9% of STATUS with the drives on. A REPLY is queued,
 * not dropped. */
#include "hal_port.h"
#include "usbd_cdc.h"
#include "usbd_core.h"

extern USBD_DescriptorsTypeDef FS_Desc;

static USBD_HandleTypeDef h_usb;
static uint8_t rx_buf[CDC_DATA_FS_MAX_PACKET_SIZE];
static uint8_t chunk[512];
static uint8_t ring[BOARD_USB_RING];
static size_t head, tail; /* read at tail, written at head, modulo the size */
static size_t status_at;  /* ring bytes up to the end of a STATUS still waiting for a transfer (0: none waits) */
static volatile bool busy;
static USBD_CDC_LineCodingTypeDef line = {115200, 0, 0, 8};
uint32_t usb_lost; /* replies that did not fit, or went nowhere */

static size_t used(void) { return (head - tail + sizeof ring) % sizeof ring; }

static bool configured(void) { return h_usb.dev_state == USBD_STATE_CONFIGURED; }
bool hal_usb_up(void) { return configured(); }

static void kick(void) {
    if (busy || head == tail) return;
    size_t n = used() < sizeof chunk ? used() : sizeof chunk;
    for (size_t i = 0; i < n; i++) chunk[i] = ring[(tail + i) % sizeof ring];
    tail = (tail + n) % sizeof ring;
    status_at = status_at > n ? status_at - n : 0;
    USBD_CDC_SetTxBuffer(&h_usb, chunk, (uint32_t)n);
    if (USBD_CDC_TransmitPacket(&h_usb) == USBD_OK) busy = true;
    else usb_lost++;
}

bool hal_usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable) {
    if (!configured()) { /* no host: nothing is in flight and nothing will be */
        busy = false;
        head = tail = status_at = 0;
        return false;
    }
    if ((droppable && (status_at || used() + n > sizeof chunk)) || sizeof ring - 1 - used() < n) {
        if (!droppable) usb_lost++;
        return false;
    }
    for (size_t i = 0; i < n; i++) ring[(head + i) % sizeof ring] = p[i];
    head = (head + n) % sizeof ring;
    if (droppable) status_at = used();
    kick();
    return true;
}

size_t hal_usb_space(void) { return configured() ? sizeof ring - 1 - used() : 0; }

static int8_t cdc_init(void) {
    USBD_CDC_SetTxBuffer(&h_usb, chunk, 0);
    USBD_CDC_SetRxBuffer(&h_usb, rx_buf);
    return USBD_OK;
}

static int8_t cdc_deinit(void) { return USBD_OK; }

static int8_t cdc_control(uint8_t cmd, uint8_t *pbuf, uint16_t length) {
    switch (cmd) {
    case 0x20: /* SET_LINE_CODING: remembered, meaningless on a bulk pipe */
        if (length >= 7) {
            line.bitrate = (uint32_t)(pbuf[0] | pbuf[1] << 8 | pbuf[2] << 16 | (uint32_t)pbuf[3] << 24);
            line.format = pbuf[4];
            line.paritytype = pbuf[5];
            line.datatype = pbuf[6];
        }
        break;
    case 0x21: /* GET_LINE_CODING */
        pbuf[0] = (uint8_t)line.bitrate; pbuf[1] = (uint8_t)(line.bitrate >> 8);
        pbuf[2] = (uint8_t)(line.bitrate >> 16); pbuf[3] = (uint8_t)(line.bitrate >> 24);
        pbuf[4] = line.format; pbuf[5] = line.paritytype; pbuf[6] = line.datatype;
        break;
    default:
        break;
    }
    return USBD_OK;
}

static int8_t cdc_receive(uint8_t *buf, uint32_t *len) {
    hal_core_usb_rx(buf, *len);
    USBD_CDC_SetRxBuffer(&h_usb, rx_buf);
    USBD_CDC_ReceivePacket(&h_usb);
    return USBD_OK;
}

static int8_t cdc_transmit_done(uint8_t *buf, uint32_t *len, uint8_t ep) {
    busy = false;
    kick();
    return USBD_OK;
}

static USBD_CDC_ItfTypeDef fops = {cdc_init, cdc_deinit, cdc_control, cdc_receive, cdc_transmit_done};

void hal_usb_init(void) {
    USBD_Init(&h_usb, &FS_Desc, 0);
    USBD_RegisterClass(&h_usb, USBD_CDC_CLASS);
    USBD_CDC_RegisterInterface(&h_usb, &fops);
    USBD_Start(&h_usb);
}
