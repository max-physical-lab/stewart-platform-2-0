# 硬體

## 2.0 CAD 裡有什麼（`cad/simplified.step`，212 個 solid）

以 CAD 為準（名稱 = `catalog.json` 的階層名）；括號內是在 CAD 中觀察到的事實。

| 群組 | 內容 | 備註 |
|---|---|---|
| `frame/` | `base_plate`、`top_plate`（藍）、`walls/wall_0..2`（琥珀）、`center_ring`、`cover`（透明） | 靜止 |
| `legs/leg_i/drive/` | `motor/`（42 步進 + SERVO42D 驅動板 + 5 mm D 軸 + M3 螺絲 ×4 + 7×3×3 墊柱 ×4，共 15 個 solid）、`motor_block`（白）、`gearbox/`（34 件，來自 `cad/full_gearbox.step`） | 馬達、輸出輪、hub 三者同軸（軸 A）。兩級 GT2 開口皮帶 20T→80T ×2 = **1:16**、中心距 60 mm、帶寬 10 mm、張緊臂 ×2；輸出輪由 35×47×7 和 15×24×5（套在馬達輪輪轂上）支撐。奇數腿鏡像。細節見 [`../mechanics.md`](../mechanics.md) §1 |
| `legs/leg_i/` 腿部 | `crank`（hub + 6 mm 軸 + 套筒；hub 用 `cad/arm.step` 的實作件：4 個 Ø4.5 孔加 Ø8 沉頭、M3 夾緊孔 Ø3.4、貼平鎖在輸出輪上，輸出輪面到曲柄軸心 13 mm（實機量，CAD 16 mm；e = −3），6 腿同一零件，`twin/hub.py`；齒輪箱外殼同檔（`twin/housing.py`）、`crank_yoke`（夾具 ×2）、`rod`（端板 ×2 + 6 mm 連桿 + 套筒）、`rod_yoke`（夾具 ×2）、`fork`（叉 ×2 + 墊片）、`mount`（三層頂座） | 每個被動關節都是一個軸承座，半徑 11.05 mm（≈608 軸承的外徑 22 mm），套筒把 6 mm 軸轉接到 8 mm 內孔 |
| `frame/camera/` | `cad/camera.step` 的相機替身（ELP 38×38 板）：在 center_ring 內、cover 正下方，鏡頭朝上 | 實際採購 DECXIN-2633V2 + 102° 無畸變鏡頭，見 [`camera.md`](camera.md)（含兩片壓克力的折射） |
| `platform/` | `moving_plate`（透明；CAD 原為 Ø220） | 頂座以 3×M3 鎖在頂板下（`twin/mating.py`）。原佈置同對腿在 home 互撞，現行設計 Ø280（工廠規格；頂座需要 ≥ Ø274.2）、厚 6 mm、r=117.5、β=8.9°、曲柄延伸 e=5 mm（`cad/plate_design.json`，`docs/mechanics.md` §5；1:1 切割圖 `cad/out/moving_plate.pdf`） |

機構細節與量測數值見 [`../mechanism.md`](../mechanism.md)。

## 已定

| 項目 | 決定 | 依據 |
|---|---|---|
| 馬達 | **MKS SERVO42D**（使用者 2026-10-18 定案，不採用 42ES）。模型擬合的工作點：vFOC 3 A、PID `[1024,10,0,0]`（PID 未定，K6） | 模擬用的模型由這顆馬達的 bench 擬合（[`../mechanics.md`](../mechanics.md) §2、`mech/servo_score.py` 逐資料集誤差）；行為見 [`servo42d-model.md`](servo42d-model.md) |
| 驅動器電源 | **24 V**（使用者 2026-10-19 定案） | 高速轉矩受電壓限制：dq 馬達模型（`balance/motor_dq.py`，規格書 R、L、Kt + 實測 0.387 N·m 上限）擬合 bench 得 13.55 V（Kt 用 bench 1 A 實測 0.190 N·m/A；規格書 0.235 給 11.8 V），所以 bench 推定是 12–14 V 級電源（推論，bench 電源沒記錄）；24 V 時 770 / 1250 / 1500 RPM 的加速轉矩 0.343 / 0.212 / 0.177 N·m，bench 的 0.181 / 0.111 / 0.093。模擬的機器（plant）與主機預算預設 24 V（`MACHINE_VDC`） |

## 尚未決定 / 不在 CAD 裡

| 項目 | 現況 | 影響 |
|---|---|---|
| 開機定位 | **減速比已定 N = 16**：單圈編碼器只能在曲柄 ±11.25° 內唯一定位，但任務工作空間的曲柄擺動是 −33°…+35°（馬達 ±1.5 圈） | 需要其一：開機時平台在已知的降落位（曲柄角落在已知 ±11° 窗內）、歸零開關或曲柄端絕對感測器（馬達已定 42D，沒有原生多圈）。見 [lessons C](lessons-from-1.0.md#c-編碼器與校正--適用加減速箱後有新問題) |
| 控制器 | **已定（2026-10-17）：STM32G474 + VP230；2026-11-24 桌上實況為兩條匯流排各三顆馬達（FDCAN2 = ID1–3、FDCAN1 = ID4–6，使用者保留）** | 韌體與接線約束見 [`controller-g474.md`](controller-g474.md)。bench 目前用 ESP32-S3 + VP230 橋接（[`firmware/can-bridge`](../../firmware/can-bridge)） |
| 各腿的 CAN 位址與方向 | ID = 腿號 + 1（全域唯一）；核心 bus 0（FDCAN2）= leg_0/1/2、bus 1（FDCAN1）= leg_3/4/5；方向在主機端處理 | 尚未寫進 `rig.json`（`motor_id` 仍是 `null`），裝機時實測確認。**2026-11-24 桌上實況**：六顆 ID 1–6，FDCAN2 = 1,2,3、FDCAN1 = 4,5,6（FDCAN3 未用）；5、6 以 0x8B 互換，`legmap` = [1,2,3,4,6,5]（placeholder，未簽核，sign/turns/zero 未量） |

## 參考文檔（從 1.0 搬入，自成一體）

- [`servo42d-model.md`](servo42d-model.md)：**SERVO42D 實測行為模型**（2.0 bench 三輪研究的整合：通訊、指令語意、控制迴路、狀態量、座標、保護、手冊勘誤、對 2.0 的含義、下一輪負載實驗）。手冊與實測衝突時以它為準。
- [`controller-g474.md`](controller-g474.md)：STM32G474 × 2 條 CAN（每條三顆）主控的設計約束（FDCAN 官方限制、每條匯流排的預算、排程、開機與故障流程、接線檢查）。
- [`g474-delivery.md`](g474-delivery.md)：G474 的 F5 送達韌體規格（主機時間標籤與軌跡重建、每顆驅動器的 tick 估計、pattern 時槽（現 3 tick 送 1；5 送 4 與 8 送 7 為備案）、匯流排派送、擷取、失效處理、設計比較、待 bench 量的假設）。
- [`lessons-from-1.0.md`](lessons-from-1.0.md)：**1.0 實機教訓精華**（CAN 同 ID 相剋、vFOC 純 P、編碼器、傾倒、安全紀律）。碰任何硬體之前必讀。
- [`servo-can-hub.md`](servo-can-hub.md)：SERVO42D ↔ 42ES 雙產品線總覽（相容矩陣、碼重映射；2.0 只用 42D，42ES 部分僅供參考）。
- [`servo42d/00-index.md`](servo42d/00-index.md)：SERVO42D/57D CAN 手冊（V1.0.9 整理版），可依指令碼查表。
- [`servo42es/00-index.md`](servo42es/00-index.md)：SERVO42ES/57ES CAN 手冊（V1.0.1 整理版，2.0 不採用，僅供參考），原始 PDF 在 `servo42es/refs/`。
- [`mega-upgrade-eval/`](mega-upgrade-eval/README.md)：1.0 時期的升級評估（ESP32-S3 + 42ES + 1:3 行星減速、BOM、接線 SVG）。**是參考，不是 2.0 的定案。**

CAN 共通事實（兩條產品線一致）：標準幀、500 kbps、位址 0x01–0x06、`CRC = (CAN_ID + 所有 data bytes) & 0xFF`、big-endian。常用指令：`0x30`/`0x35` 讀取編碼器、`0x92` 把當前位置設為零點、`0xF3` 使能、`0xF5` 絕對位置模式（可即時更新目標）、`0xF7` 緊急停止、`0x8C` 設定回覆模式（no-ack）。
