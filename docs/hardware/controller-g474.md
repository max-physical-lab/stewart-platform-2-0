# 主控：STM32G474 × 3 條 CAN（設計約束）

> 2026-10-17 使用者定案：**STM32G474，FDCAN1/2/3 各接一顆 VP230，每條匯流排兩顆 SERVO42D**。
> 本檔只列「韌體與接線必須遵守的事」：
> - 官方事實（附出處）
> - 由 bench 實測推得的約束（出處見 [`servo42d-model.md`](servo42d-model.md)）
>
> 未在 G474 上驗證的部分標 ⚠️。

## 0. 拓撲

```
            ┌ FDCAN1 ─ VP230* ─┬─ ID1 (leg_0) [120Ω]   ← 方位角 90° 那一對
            │                  └─ ID2 (leg_1) [120Ω]
STM32G474 ──┼ FDCAN2 ─ VP230* ─┬─ ID3 (leg_2) [120Ω]   ← 210°
 (HSE 晶振) │                  └─ ID4 (leg_3) [120Ω]
            └ FDCAN3 ─ VP230* ─┬─ ID5 (leg_4) [120Ω]   ← 330°
                               └─ ID6 (leg_5) [120Ω]
 * 拆掉 VP230 模組上的 120R：兩顆 42D 板都自帶 120 Ω（使用者確認），它們就是匯流排的兩端
```

- **終端**：42D 驅動板自帶 120 Ω，常見 VP230 模組也自帶一顆（絲印「120R」，焊死、沒有跳線）。三顆並聯 = 40 Ω，超出規格。→ VP230 放在兩顆馬達中間（短分支），**拆掉 VP230 模組的 120R**。兩顆馬達當端點，不用動馬達板。

- **配對 = 機構上的同一對腿**（[`../mechanism.md`](../mechanism.md)：三對腿中心 90°/210°/330°，`leg_0..5` 從 +X 起逆時針）→ 線最短。
- **ID 全域唯一（1–6）**，不要每條都用 1、2：
  - 插錯匯流排會被 ID 過濾抓到，而不是默默驅動錯的腿；
  - 遙測、log 的 ID 就等於腿號 +1；
  - 撞 ID（lesson A1）的可能只剩一種：同一條匯流排上兩顆設成同 ID。
- 方向：奇數腿鏡像。**在主機端用符號處理**（`0x86` 只對脈衝模式有效）。

## 1. 官方事實

| 項目 | 事實 | 出處 |
|---|---|---|
| G474 FDCAN | 3 個實體（FDCAN1/2/3），共用 3 KB message RAM | DS12288 datasheet |
| **每個 FDCAN 的 message RAM 固定配置** | 標準 ID 濾波器 28、擴充 8、**RX FIFO0/FIFO1 各 3 個**、TX event FIFO 3、**TX FIFO/Queue 3 個** | ST HAL `stm32g4xx_hal_fdcan.c`：`SRAMCAN_FLS_NBR 28`、`RF0_NBR 3`、`RF1_NBR 3`、`TFQ_NBR 3`（M_CAN 原生可到 32/64，G4 只接了這些） |
| TX 模式 | FIFO 模式依放入順序發送；Queue 模式依 ID 優先（同 ID 依 buffer 索引）→ 同一顆馬達的幀可能被重排 | RM0440 FDCAN 章 |
| Bus-off | M_CAN 進 bus-off 會設 `CCCR.INIT`，**不會自己回來**：要由軟體清 INIT，再等 129×11 個隱性位元 | RM0440 |
| 時鐘 | FDCAN 核心時鐘可選 HSE／PLLQ／PCLK1 | RM0440 RCC `CCIPR.FDCANSEL` |
| VP230（SN65HVD230） | 3.3 V，≤1 Mbps；**Rs 腳**：接 GND 是高速模式，串電阻是斜率控制，拉高則待機 | TI datasheet |
| SERVO42D 端 | 收發器 TJA1051T；支援 125k/250k/500k/1M；電流 20 kHz、速度與位置環 10 kHz | [`servo42d/02`](servo42d/02-specs-and-modes.md) |
| 42D @ 1 Mbps | 韌體缺陷：閒置約 5 s 以上會全聾約 4.2 s（500k 沒有這問題） | [lessons A9](lessons-from-1.0.md#a-can-匯流排servo42d500-kbps-直接適用) |

## 2. Bench 推得的硬約束（不管用什麼 MCU 都成立）

| # | 約束 | 依據 |
|---|---|---|
| C1 | **每顆馬達每 tick（0.995 ms）只服務 1 個本 ID 幀**；no-ack 的 F5 也算。→ 每顆的 F5 率 + 讀取率 ≤ **900 幀/s**（tick 上限 1005/s，留 10%） | model §1 |
| C2 | 每顆最多 **1 個未回請求**（送出 +1、收到該 ID 任一幀 −1）；150 ms 都沒回才放棄，放棄後等匯流排安靜 3 ms 再送 | model §1（撞幀機制） |
| C3 | 只用 `8C 00 00`（no-ack）；**不開**自動回報 0x01、完成回覆、同步旗標 0x4A | model §1、§2 |
| C4 | 設定寫入（0x83、0x9D…）在運轉中會被拒；0x9D/0x4A/0x8D 寫入要 5.4 ms（推測寫 flash）→ 開機時先用 `0x00` 讀回比對，不同才寫 | model §1–2 |
| C5 | 0x3D 解除後 +215 ms 起有 100 ms 聽不到，**但照收進佇列**：這段時間對該顆只能送 0 個請求 | model §1 |
| C6 | 停止用 F5「目標 = 現位」或 F7。**不要 `F3 0`、不要讓 0x9D 跳脫來停**：失能 = 該腿失去力矩，負載下會下墜（下墜多快取決於 E5 的反驅扭矩） | model §2、§6，[lessons D](lessons-from-1.0.md#d-機構與安全--原理適用數值要用-20-幾何重算) |

## 3. 每條匯流排的預算（500 kbps，兩顆）

幀長 47 + 8n bit（含 IFS；n = 資料位元組）：8 位元組 111 bit；位元填充約 +10% → 0.244 ms，2 位元組 0.139 ms。

| 排程（每顆） | 每顆幀/s | 匯流排負載 | 判定 |
|---|---|---|---|
| **F5 鎖每顆的 tick，5 tick 送 4 + 讀取 100 Hz（採用，[g474-delivery](g474-delivery.md)）** | 904 | 46% | tick 上限的 90%（同 C1 的餘量）：每 10 tick 有一個空著 |
| F5 800 Hz 計時器 + 讀取 100 Hz（舊） | 900 | 47% | C1 剛好，但計時器對 tick 拍頻：參考停 0–3 tick（spread 6.36 ms） |
| F5 500 Hz + 讀取 400 Hz | 900 | 41% | 讀取多，但控制率低 |
| F5 1000 Hz + 不讀 | 1000 | 49% | ✗ 吃滿 tick，連狀態都讀不到 |
| F5 1000 Hz + 讀取 100 Hz | 1100 | 54% | ✗ 超過 C1，馬達端排隊 |

- **瓶頸在馬達，不在匯流排**：三條匯流排已經把 1.0 的匯流排瓶頸（A8：六顆 F5 = 1.46 ms）消掉了。換 1 Mbps **沒有收益**，還會踩到 A9 → **維持 500 kbps**。
- 讀取 100 Hz/顆就夠監視（1.0 也是 100 Hz，見 A7）。內容輪流讀：0x31 為主，0x3E/0x3A 穿插（0x3A 是 §6 跳脫判定要的；0x39 韌體沒有用到它的決策，需要時再插）。模擬（`host/fwreads.py`）：0x31、0x31、0x3E、0x31、0x31、0x3A 輪替，F3 之後的檢查插隊問 0x3A，讀到 0x3A = 0 先問 0x3E。估計速度時用該顆編碼器自己的時間戳（A7）。
- **讀數到主機的速率與延遲**（RL 觀測的讀取路徑模型 `rl/encoder.py` 依此；主機端 `host/host.py` `Host.reads`，唯讀）：
  | 量 | 值 | 來源 |
  |---|---|---|
  | 每顆讀取槽 | 100 Hz（10 ms） | 本節排程表（採用列） |
  | 角度讀數（0x31）比例 | 6 槽中 4 槽 → 位置讀數間隔 10 或 20 ms | `host/fwreads.py` `ROTATION`（**ASSUMED**：本節未定輪替） |
  | 請求到取樣 | 0–1 ms（等下一個驅動 tick 服務） | C1（F5 tick ~1 kHz）；**ASSUMED** 均勻 |
  | 回覆在匯流排上 | 0.24 ms（8 位元組幀） | 本節幀長 |
  | G474 → 主機 | 合計取 2 ms（回覆 + 下一個 USB tick + USB 傳輸） | **ASSUMED**，待實機量 |
  | 時戳 | 每顆讀數帶 G474 自己的時戳，主機經 `host/clocksync.py` 換算 → 年齡已知 | §5、A7 |
  | 量化 | 0x31：每馬達圈 16384 計數（曲柄端 ÷ 減速比 16） | [servo42d-model](servo42d-model.md) §0x35／0x31 |
  ASSUMED 三項是實機上線時要量的（延遲 = 主機收到時刻 − 換算後的 G474 時戳）。
- [`../mechanics.md`](../mechanics.md) §4.2 的「F5 1000 Hz」在這顆馬達上做不到（C1）；800 Hz 與 1000 Hz 的轉矩抖動差多少，要回模擬確認（見 [model K1](servo42d-model.md#8-對-20-的含義n--16-皮帶減速)）。

**時間對齊**：
- 三條匯流排同時發送，彼此不排隊。同一條上的第二顆晚 0.24 ms。
- 每顆馬達的 tick 相位各自獨立、會漂移（馬達時脈偏差 0.35%），所以每腿命令生效延遲在一個 tick 的範圍內各自不同（模型：擬合的 td − 0.09 … td + 0.90 ms，`balance/drive.py` `BENCH_SERVE`；bench 只看到一個相位，K7）。
- → 腿間偏斜 ≤ ~1.3 ms，無法用同步旗標消除（C3）。**已做 tick 相位對齊**：G474 由讀取回覆估每顆的 tick，F5 對準它送，目標取主機軌跡在該幀保持期間中點的值，偏斜因此被軌跡內插吸收（[g474-delivery](g474-delivery.md)）。

## 4. FDCAN 設定（每個實體相同）

| 項 | 設定 | 理由 |
|---|---|---|
| 格式 | Classic CAN（`FDCAN_FRAME_CLASSIC`）、標準 ID、無 BRS | 42D 只有 classic |
| 位元時序 | 時鐘取自 **HSE**（晶振）。tq = 10 MHz、20 tq：Seg1 15、Seg2 4、**SJW 4** → 取樣點 80% | 與 bench 的 ESP32 `TWAI_TIMING_CONFIG_500KBITS` 相同（已驗證）。容差 ≈ 0.78%，而馬達時脈已偏 +0.35% → **不可用 HSI**（±1%） |
| 濾波 | 標準 ID 精確比對：只收這條匯流排的兩個 ID → FIFO0；其他拒收 | 回覆以 ID 對應馬達 |
| RX | FIFO0 新訊息中斷，在 ISR 內立刻取出（只有 3 格） | 依 C2，每條最多同時 2 個回覆在路上，不會溢位；ISR 被長時間擋住就會溢位 |
| TX | **FIFO 模式**（`FDCAN_TX_FIFO_OPERATION`），硬體 FIFO 每條同時最多 1 幀；順序與時刻由派送 ISR 決定（截止時間優先、回覆窗淨空、會遲到就跳過：[g474-delivery](g474-delivery.md) §4.3）；TX 完成中斷讀 TIM2 記每幀結束、TX event FIFO 記 SOF（g474-delivery §3、§4.2） | Queue 模式會依 ID 重排；硬體排隊會讓幀晚到別的 tick |
| 自動重傳 | 開（預設） | 撞幀只來自同 ID，已由 C2 消除；另外加看門狗：一幀卡在 TX 超過 20 ms 就取消（`TXBCR`）並記錄 |
| 錯誤 | 每 1 ms 讀 `ECR`（TEC/REC）、`PSR`（LEC/EP/BO）進遙測，欄位命名 `tec`/`rec` | lesson A5 |
| Bus-off | 清 INIT 自動恢復，計數；恢復後該匯流排靜默 50 ms；10 s 內 ≥3 次 → 全系統 fault | lesson A2 L2；**42D 自己 bus-off 只能斷電**（A3） |

## 5. 排程（主迴圈）

IK、設定點濾波、規劃、安全檢查都在 PC（`host/`，2026-10-17 定案）；G474 只做曲柄角 → F5 與編碼器讀取。PC ↔ G474 的介面＝`host/machine.py`（模擬端 `SimMachine` = `host/firmware.py`，照本節與 §6 實作：開機、致能、放開、停止、故障與清除）：

```
USB 收到（PC 每 tick 一幀，800 Hz）：6 個曲柄角 + 主機時間標籤 → 軌跡（最近三幀的二次式，g474-delivery §2）
派送 ISR（TIM2 比較，每顆自己的 tick）：5 tick 中 4 個送 F5（acc=0，目標 = 軌跡在該幀保持中點 − LAG，
  乘該腿符號；目標沒變也照送：同時是 0x98 的心跳），第 5 個是空檔、隔一次放讀取（100 Hz，同匯流排兩顆錯開 2.5 tick）
  未鎖定的驅動器：800 Hz 計時器送軌跡（g474-delivery §4、§4.4）
RX ISR：依 ID 解碼 → SOF 時間戳（FDCAN 外部時間戳）→ 該顆 tick 估計（g474-delivery §3）→ 該顆未回請求 −1
USB 送出（每 tick）：每顆最新的曲柄角（0x31 位置）與各自的時間戳（G474 自己的時鐘；另附送出時刻與 G474 對主機幀的最小偏移，主機以 NTP 的 (下行 − 上行)/2 對時：`host/clocksync.py`，audit A30a）；速率由主機用每顆自己的兩次讀數與時間戳估（A7；不另讀 0x32，省匯流排預算；host/machine.py `Status`）
```

- PC 的幀斷了（USB 逾時）：F5 照送最後的目標（保持），**PC 靜默 250 ms（on 時，沒有任何有效幀）→ G474 自己 fault 並保持**（各腿保持最後目標、0x98 心跳照送，絕不 release、絕不自動 enable；實作 `host/firmware.py` `USB_FAULT`，C 同）。這是主機當機、拔線、USB 接收卡死時的最後防線；主機自己的偵測更快（見下，50 ms）。不要讓 0x98 心跳跟著停。
- **線上格式**（USB CDC 的位元組流）：`host/wire.py` 檔頭是規格，主機（`host/realmachine.py`）、模擬的 G474（`host/emulator.py`）與韌體（`firmware/g474/`）共用同一份（`tests/fixtures/wire_frames.json` 是兩邊共用的黃金向量）：COBS 分幀（標準 COBS：滿 254 個非零位元組的 run 後不加 0x01）+ CRC-16/CCITT-FALSE（`binascii.crc_hqx`，check 0x29B1）；向下 TARGET（主機標籤 int64 µs + 6×float32 曲柄角）、POWER（enable/release/stop/clear，回 REPLY：拒絕的理由）、CONFIG（每腿 CAN 位址、方向、圈數：`host/calib.py`）；向上每個 F5 timer tick 一個 STATUS（序號、狀態、驅動狀態、`tgt`/`ack`、fault 文字、韌體原始碼 hash、config CRC、`now`/`off`、六個讀數的時間戳與曲柄角）。PC 這邊斷線時的行為（`stop`，不 `release`）見 architecture.md「實機與模擬機」。

- 讀取跟控制解耦（A7）；檔位：ACTIVE 800 Hz／SETTLED 50 Hz／IDLE 10 Hz F5 + 讀取（≥10 Hz 才餵得到 0x98 的 300 ms）。**檔位只管 CAN 上的 F5 與讀取，不管 USB 的 STATUS**：STATUS 固定 800 Hz（F5 timer 的每一 tick），任何狀態、任何檔位都一樣。主機以「STATUS 靜默 50 ms（`LINK_TIMEOUT`，= 40 個報告）」判斷斷線並送 `stop`，STATUS 若降到 10 Hz 就會在 IDLE 誤判斷線、不斷重連。
- **CONFIG 規則**：G474 只在 `off` 或 `booting` 接受 CONFIG（REPLY ok=1）；其他狀態一律 ok=0（含相同內容），不改任何東西。通電的驅動器下改腿↔位址、方向或圈數，下一個 TARGET 會讓某顆曲柄跳 22.5°（一圈）或朝反方向轉。主機因此：先等第一個 STATUS，再依 `state`/`cfg` 判斷；`cfg` 不符且 `off`/`booting` → 才送 CONFIG；`cfg` 不符且已通電 → 拒絕連線並說明（操作員 stop + release，或 G474 斷電重上）；`cfg` 相符 → 不送；連上時發現 `on`/`enabling` → 送 `stop`，絕不接手繼續跑。
- **`qok`（STATUS 尾端，`ack` 之後）**：bit i = 第 i 腿的 q 有效。不安全重啟後 G474 可能不知道真實曲柄位置，那幾腿填 0；主機視其 q 為未知（NaN），不送任何 TARGET、拒絕 Enable 與（未 force 的）Release。POWER 另有 `reboot`（動作碼 5，payload 多一個腿索引 0–5，只在 off/fault）。
- **聽得見的證明**：STATUS 帶 `tgt`（已套用的 TARGET 幀數，mod 65536）與 `ack`（最後處理的 POWER/CONFIG seq）。主機送了 TARGET 而 `tgt` 不動（任何狀態）＝ G474 的 USB 接收卡死（deaf），視同斷線：stop、重連、不 enable；POWER 沒收到 REPLY 時，`ack` 區分「它處理了，REPLY 丟了」與「它根本沒聽到」。
- 控制 task 不准 busy-wait（lesson E）。

## 6. 開機與故障

**開機（每顆依序做；馬達保持失能，坐在降落位）**：
1. 掃描：對 ID 1–6 各送 `0x40`（版本），確認每顆在預期的匯流排上（C2 規則下逐顆送）。
2. `8C 00 00` → `0x82` 確認 SR_vFOC → `0x83` 電流 → `0x96` PID（每次開機都要下，lesson B）→ `0x95` → `0x9D` → `0x98`（300 ms）→ `0x4A 00`、`0x01 31 00 00`（確保關閉）。4A/9D 依 C4 先讀後寫。
3. 讀 `0x35` mod 16384 → 由降落位的已知曲柄窗推出圈數 → 主機原點。
4. `0x92` → `F3 1`（在現位使能，不會跳）→ F5 = 現位 → min-jerk 回 home。

**故障**：

| 事件 | 偵測 | 處置 |
|---|---|---|
| 0x9D 跳脫 | 0x3E = 1 或 0x3A = 0 | 其餘五顆 F5 保持現位 → 排除原因 → `0x3D`（不回覆；之後 300 ms 內不送請求）→ 等 1.4 s 自動重新致能 → 座標重同步（model §5）→ 緩慢回 home |
| 單顆無回應 | 未回請求 150 ms 逾時 ×3 | 視為 fault：其他腿保持；那顆有 0x98，300 ms 後自己停 |
| 匯流排 bus-off | `PSR.BO` | §4 的恢復程序；如果是馬達端 bus-off → 該顆斷電重上 → 只對該顆重跑開機步驟 2–4（不必重開主控，A4 的根因是座標在主控、已由步驟 3 解決） |
| 主控當機 | — | 六顆都有 0x98，300 ms 內硬停並保持致能 |

## 7. 接線檢查（上電前）

- 斷電量每條匯流排 CANH–CANL ≈ **60 Ω**（兩顆 42D 各 120 Ω）。量到約 40 Ω 表示 VP230 的 120R 還在。bench 的單顆接法（VP230 + 一顆 42D）本來就是 60 Ω，所以那組模組不必拆。
- VP230 的 Rs 接 GND（高速）；3.3 V 供電，與 G474 共地；馬達 24 V 的地也要跟控制器共地（非隔離）。
- CANH/CANL 用絞線，GND 隨線走（1.0 的經驗：20 cm 杜邦線在 500k 沒問題，A6）。

## 8. 從 ESP32 bridge 移植 / 尚未驗證

- 移植：[`firmware/can-bridge/src/main.cpp`](../../firmware/can-bridge/src/main.cpp) 的未回請求計數（`expectReply`／150 ms 放棄／3 ms 靜默）、告警格式。
- ⚠️ 未驗證：
  - G474 FDCAN 與 42D 的互通（取樣點 80% 應該可以）；
  - 兩顆同匯流排時，馬達之間互相 ACK 的時脈容差——上機前用自動回報週期量**每顆**的時脈偏差，1 秒就夠；
  - 六顆實際的偏斜（mechanics E8）。
