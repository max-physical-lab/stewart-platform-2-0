/* ST's USB device library on the G474's USB peripheral: the low-level glue (the library's USBD_LL_* over the HAL's PCD)
 * and the PCD callbacks back into the library. The usual one for a full-speed device; nothing here is specific to us. */
#include "hal_port.h"
#include "usbd_core.h"
#include "usbd_cdc.h"

PCD_HandleTypeDef hpcd_USB_FS;

void HAL_PCD_MspInit(PCD_HandleTypeDef *h) {
    if (h->Instance != USB) return;
    /* PA11 (DM) and PA12 (DP) are the USB's own pins on the G4: the peripheral takes them, no alternate function to set */
    __HAL_RCC_USB_CLK_ENABLE();
    HAL_NVIC_SetPriority(USB_LP_IRQn, HAL_PRIO_CORE, 0);
    HAL_NVIC_EnableIRQ(USB_LP_IRQn);
}

void USB_LP_IRQHandler(void) {
    ISR_ENTER();
    HAL_PCD_IRQHandler(&hpcd_USB_FS);
    ISR_LEAVE(ISR_USB);
}

static USBD_StatusTypeDef status(HAL_StatusTypeDef s) { return s == HAL_OK ? USBD_OK : s == HAL_BUSY ? USBD_BUSY : USBD_FAIL; }

/* ---- PCD callbacks into the library ---- */
void HAL_PCD_SetupStageCallback(PCD_HandleTypeDef *h) { USBD_LL_SetupStage(h->pData, (uint8_t *)h->Setup); }
void HAL_PCD_DataOutStageCallback(PCD_HandleTypeDef *h, uint8_t ep) { USBD_LL_DataOutStage(h->pData, ep, h->OUT_ep[ep].xfer_buff); }
void HAL_PCD_DataInStageCallback(PCD_HandleTypeDef *h, uint8_t ep) { USBD_LL_DataInStage(h->pData, ep, h->IN_ep[ep].xfer_buff); }
void HAL_PCD_SOFCallback(PCD_HandleTypeDef *h) { USBD_LL_SOF(h->pData); }
void HAL_PCD_ResetCallback(PCD_HandleTypeDef *h) {
    USBD_LL_SetSpeed(h->pData, USBD_SPEED_FULL);
    USBD_LL_Reset(h->pData);
}
void HAL_PCD_SuspendCallback(PCD_HandleTypeDef *h) { USBD_LL_Suspend(h->pData); }
void HAL_PCD_ResumeCallback(PCD_HandleTypeDef *h) { USBD_LL_Resume(h->pData); }
void HAL_PCD_ISOOUTIncompleteCallback(PCD_HandleTypeDef *h, uint8_t ep) { USBD_LL_IsoOUTIncomplete(h->pData, ep); }
void HAL_PCD_ISOINIncompleteCallback(PCD_HandleTypeDef *h, uint8_t ep) { USBD_LL_IsoINIncomplete(h->pData, ep); }
void HAL_PCD_ConnectCallback(PCD_HandleTypeDef *h) { USBD_LL_DevConnected(h->pData); }
void HAL_PCD_DisconnectCallback(PCD_HandleTypeDef *h) { USBD_LL_DevDisconnected(h->pData); }

/* ---- the library's low level ---- */
USBD_StatusTypeDef USBD_LL_Init(USBD_HandleTypeDef *pdev) {
    hpcd_USB_FS.pData = pdev;
    pdev->pData = &hpcd_USB_FS;
    hpcd_USB_FS.Instance = USB;
    hpcd_USB_FS.Init.dev_endpoints = 8;
    hpcd_USB_FS.Init.speed = PCD_SPEED_FULL;
    hpcd_USB_FS.Init.phy_itface = PCD_PHY_EMBEDDED;
    hpcd_USB_FS.Init.Sof_enable = DISABLE;
    hpcd_USB_FS.Init.low_power_enable = DISABLE;
    hpcd_USB_FS.Init.lpm_enable = DISABLE;
    hpcd_USB_FS.Init.battery_charging_enable = DISABLE;
    if (HAL_PCD_Init(&hpcd_USB_FS) != HAL_OK) return USBD_FAIL;
    HAL_PCDEx_PMAConfig(&hpcd_USB_FS, 0x00, PCD_SNG_BUF, 0x40);  /* EP0 OUT, IN, the CDC data pair and its command endpoint: */
    HAL_PCDEx_PMAConfig(&hpcd_USB_FS, 0x80, PCD_SNG_BUF, 0x80);  /* 64 bytes of packet memory each */
    HAL_PCDEx_PMAConfig(&hpcd_USB_FS, 0x81, PCD_SNG_BUF, 0xC0);
    HAL_PCDEx_PMAConfig(&hpcd_USB_FS, 0x01, PCD_SNG_BUF, 0x100);
    HAL_PCDEx_PMAConfig(&hpcd_USB_FS, 0x82, PCD_SNG_BUF, 0x140);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_DeInit(USBD_HandleTypeDef *p) { return status(HAL_PCD_DeInit(p->pData)); }
USBD_StatusTypeDef USBD_LL_Start(USBD_HandleTypeDef *p) { return status(HAL_PCD_Start(p->pData)); }
USBD_StatusTypeDef USBD_LL_Stop(USBD_HandleTypeDef *p) { return status(HAL_PCD_Stop(p->pData)); }
USBD_StatusTypeDef USBD_LL_OpenEP(USBD_HandleTypeDef *p, uint8_t ep, uint8_t type, uint16_t mps) {
    return status(HAL_PCD_EP_Open(p->pData, ep, mps, type));
}
USBD_StatusTypeDef USBD_LL_CloseEP(USBD_HandleTypeDef *p, uint8_t ep) { return status(HAL_PCD_EP_Close(p->pData, ep)); }
USBD_StatusTypeDef USBD_LL_FlushEP(USBD_HandleTypeDef *p, uint8_t ep) { return status(HAL_PCD_EP_Flush(p->pData, ep)); }
USBD_StatusTypeDef USBD_LL_StallEP(USBD_HandleTypeDef *p, uint8_t ep) { return status(HAL_PCD_EP_SetStall(p->pData, ep)); }
USBD_StatusTypeDef USBD_LL_ClearStallEP(USBD_HandleTypeDef *p, uint8_t ep) { return status(HAL_PCD_EP_ClrStall(p->pData, ep)); }

uint8_t USBD_LL_IsStallEP(USBD_HandleTypeDef *p, uint8_t ep) {
    PCD_HandleTypeDef *h = p->pData;
    return (ep & 0x80U) ? h->IN_ep[ep & 0x7FU].is_stall : h->OUT_ep[ep & 0x7FU].is_stall;
}

USBD_StatusTypeDef USBD_LL_SetUSBAddress(USBD_HandleTypeDef *p, uint8_t addr) { return status(HAL_PCD_SetAddress(p->pData, addr)); }
USBD_StatusTypeDef USBD_LL_Transmit(USBD_HandleTypeDef *p, uint8_t ep, uint8_t *buf, uint32_t size) {
    return status(HAL_PCD_EP_Transmit(p->pData, ep, buf, size));
}
USBD_StatusTypeDef USBD_LL_PrepareReceive(USBD_HandleTypeDef *p, uint8_t ep, uint8_t *buf, uint32_t size) {
    return status(HAL_PCD_EP_Receive(p->pData, ep, buf, size));
}
uint32_t USBD_LL_GetRxDataSize(USBD_HandleTypeDef *p, uint8_t ep) { return HAL_PCD_EP_GetRxCount(p->pData, ep); }
void USBD_LL_Delay(uint32_t ms) { HAL_Delay(ms); }

void *USBD_static_malloc(uint32_t size) {
    static uint32_t mem[(sizeof(USBD_CDC_HandleTypeDef) + 3U) / 4U + 1U]; /* one class instance, ever */
    (void)size;
    return mem;
}
void USBD_static_free(void *p) { (void)p; }
