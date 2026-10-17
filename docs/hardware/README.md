# 硬體

## 2.0 CAD 裡有什麼（`cad/simplified.step`，212 個 solid）

以 CAD 為準（名稱 = `catalog.json` 的階層名）；括號內是在 CAD 中觀察到的事實。

| 群組 | 內容 | 備註 |
|---|---|---|
| `frame/` | `base_plate`、`top_plate`（藍）、`walls/wall_0..2`（琥珀）、`center_ring`、`center_deck`（灰） | 靜止 |
| `legs/leg_i/drive/` | `motor/`（42 步進 + SERVO42D 驅動板 + 5 mm D 軸 + M3 螺絲 ×4 + 7×3×3 墊柱 ×4，共 15 個 solid）、`motor_block`（白）、`gearbox`（藍） | 馬達、減速箱、hub 三者同軸（軸 A）。**減速箱在 CAD 中被簡化成單一 solid**，內部結構與減速比不在模型裡 |
| `legs/leg_i/` 腿部 | `crank`（hub + 6 mm 軸 + 套筒）、`crank_yoke`（夾具 ×2）、`rod`（端板 ×2 + 6 mm 連桿 + 套筒）、`rod_yoke`（夾具 ×2）、`fork`（叉 ×2 + 墊片）、`mount`（三層頂座） | 每個被動關節都是一個軸承座，半徑 11.05 mm（≈608 軸承的外徑 22 mm），套筒把 6 mm 軸轉接到 8 mm 內孔 |
| `frame/camera/` | `cad/camera.step` 的相機替身（ELP 38×38 板）：在 center_ring 內、cover 正下方，鏡頭朝上 | 實際採購 DECXIN-2633V2 + 102° 無畸變鏡頭，見 [`camera.md`](camera.md)（含兩片壓克力的折射） |
| `platform/` | `top_disk`（Ø220，灰） | ⚠️ 頂座位在 r≈158 mm，圓盤只到 r=110 mm，**在 CAD 中沒有實體連接** |

機構細節與量測數值見 [`../mechanism.md`](../mechanism.md)。

## 尚未決定 / 不在 CAD 裡

| 項目 | 現況 | 影響 |
|---|---|---|
| 減速比 N | 減速箱在 CAD 中已簡化，數值不明 | 馬達角 = N × 曲柄角；也影響單圈編碼器能唯一定位的曲柄範圍（±180°/N，見 [lessons C](lessons-from-1.0.md#c-編碼器與校正--適用加減速箱後有新問題)） |
| 馬達型號 | CAD 放的是 SERVO42D | 若換成 42ES：協議位元組相容，但沒有 CAN PID、需要 `0x60` 存檔、有原生多圈。對照表見 [`servo-can-hub.md`](servo-can-hub.md) |
| 控制器 | 未定 | 1.0 最後的狀態是 ESP32 / ESP32-S3 TWAI + VP230，另外做過 Pi + CANable 的部署嘗試。1.0 時期的選型評估見 [`mega-upgrade-eval/`](mega-upgrade-eval/README.md) |
| 各腿的 CAN 位址與方向 | 未定 | 2.0 的腿編號是從 +X 起逆時針、依曲柄方位角排序；`rig.json` 中的 `motor_id` 目前是 `null` |

## 參考文檔（從 1.0 搬入，自成一體）

- [`lessons-from-1.0.md`](lessons-from-1.0.md)：**1.0 實機教訓精華**（CAN 同 ID 相剋、vFOC 純 P、編碼器、傾倒、安全紀律）。碰任何硬體之前必讀。
- [`servo-can-hub.md`](servo-can-hub.md)：SERVO42D ↔ 42ES 雙產品線總覽（相容矩陣、碼重映射）。
- [`servo42d/00-index.md`](servo42d/00-index.md)：SERVO42D/57D CAN 手冊（V1.0.9 整理版），可依指令碼查表。
- [`servo42es/00-index.md`](servo42es/00-index.md)：SERVO42ES/57ES CAN 手冊（V1.0.1 整理版），原始 PDF 在 `servo42es/refs/`。
- [`mega-upgrade-eval/`](mega-upgrade-eval/README.md)：1.0 時期的升級評估（ESP32-S3 + 42ES + 1:3 行星減速、BOM、接線 SVG）。**是參考，不是 2.0 的定案。**

CAN 共通事實（兩條產品線一致）：標準幀、500 kbps、位址 0x01–0x06、`CRC = (CAN_ID + 所有 data bytes) & 0xFF`、big-endian。常用指令：`0x30`/`0x35` 讀取編碼器、`0x92` 把當前位置設為零點、`0xF3` 使能、`0xF5` 絕對位置模式（可即時更新目標）、`0xF7` 緊急停止、`0x8C` 設定回覆模式（no-ack）。
