/* The USB device's descriptors (board.h has the ids and names); the serial number is the chip's unique id, so two
 * controllers on one PC are told apart. */
#include "hal_port.h"
#include "usbd_core.h"
#include "usbd_ctlreq.h"

#define LANGID 0x0409U /* English (US) */

__ALIGN_BEGIN static uint8_t device_desc[USB_LEN_DEV_DESC] __ALIGN_END = {
    0x12, USB_DESC_TYPE_DEVICE, 0x00, 0x02,             /* USB 2.00 */
    0x02, 0x02, 0x00,                                   /* a communications device (CDC) */
    USB_MAX_EP0_SIZE, LOBYTE(BOARD_USB_VID), HIBYTE(BOARD_USB_VID), LOBYTE(BOARD_USB_PID), HIBYTE(BOARD_USB_PID),
    0x00, 0x01,                                         /* device release 1.00 */
    USBD_IDX_MFC_STR, USBD_IDX_PRODUCT_STR, USBD_IDX_SERIAL_STR, USBD_MAX_NUM_CONFIGURATION,
};

__ALIGN_BEGIN static uint8_t langid_desc[USB_LEN_LANGID_STR_DESC] __ALIGN_END = {
    USB_LEN_LANGID_STR_DESC, USB_DESC_TYPE_STRING, LOBYTE(LANGID), HIBYTE(LANGID),
};

__ALIGN_BEGIN static uint8_t str_desc[USBD_MAX_STR_DESC_SIZ] __ALIGN_END;

static uint8_t *device(USBD_SpeedTypeDef speed, uint16_t *len) {
    (void)speed;
    *len = sizeof device_desc;
    return device_desc;
}

static uint8_t *langid(USBD_SpeedTypeDef speed, uint16_t *len) {
    (void)speed;
    *len = sizeof langid_desc;
    return langid_desc;
}

static uint8_t *text(const char *s, uint16_t *len) {
    USBD_GetString((uint8_t *)s, str_desc, len);
    return str_desc;
}

static uint8_t *manufacturer(USBD_SpeedTypeDef speed, uint16_t *len) { (void)speed; return text(BOARD_USB_MANUFACTURER, len); }
static uint8_t *product(USBD_SpeedTypeDef speed, uint16_t *len) { (void)speed; return text(BOARD_USB_PRODUCT, len); }
static uint8_t *config(USBD_SpeedTypeDef speed, uint16_t *len) { (void)speed; return text("CDC", len); }
static uint8_t *interface(USBD_SpeedTypeDef speed, uint16_t *len) { (void)speed; return text("CDC", len); }

static uint8_t *serial(USBD_SpeedTypeDef speed, uint16_t *len) {
    static char s[25];
    const uint32_t *uid = (const uint32_t *)UID_BASE;
    static const char hex[] = "0123456789ABCDEF";
    (void)speed;
    for (int w = 0; w < 3; w++)
        for (int i = 0; i < 8; i++) s[w * 8 + i] = hex[(uid[w] >> (28 - 4 * i)) & 0xF];
    s[24] = 0;
    return text(s, len);
}

USBD_DescriptorsTypeDef FS_Desc = {device, langid, manufacturer, product, serial, config, interface};
