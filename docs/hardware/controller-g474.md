# 主控：STM32G474 × 2 條 CAN（設計約束）

> 2026-10-17 使用者定案 STM32G474 + VP230；**2026-11-24 桌上實況（使用者保留、不重接）：兩條匯流排各三顆 SERVO42D**（原設計是三條各兩顆）。韌體核心與 Python 鏡像已改成每條三顆（[g474-delivery](g474-delivery.md) §0）。
> 本檔只列「韌體與接線必須遵守的事」：
> - 官方事實（附出處）
> - 由 bench 實測推得的約束（出處見 [`servo42d-model.md`](servo42d-model.md)）
>
> 未在 G474 上驗證的部分標 ⚠️。

## 0. 拓撲

```
            ┌ FDCAN2 ─ VP230* ─┬─ ID1 (leg_0) [120Ω]   ← 核心的 bus 0
            │                  ├─ ID2 (leg_1)
STM32G474 ──┤                  └─ ID3 (leg_2)
 (HSE 晶振) │
            └ FDCAN1 ─ VP230* ─┬─ ID4 (leg_3) [120Ω]   ← 核心的 bus 1
                               ├─ ID5 (leg_4)    （桌上 5、6 以 0x8B 互換：legmap = [1,2,3,4,6,5]，
                               └─ ID6 (leg_5)      `<state>/calibration.json`，placeholder 未簽核）
            FDCAN3 不接（BUS_OFF 是正常的）
```

- **核心的 bus 號 = 驅動器 ID 分組**：`bus = (ID − 1) / 3`（`fw_config.c`；ID 1–3 → bus 0，4–6 → bus 1）。HAL 把 bus 0 接到 FDCAN2、bus 1 接到 FDCAN1（`board.h` `BOARD_DRIVE_CAN_LIST`；`BOARD_CAN_LIST` 是三條 FDCAN 的原序）。沒有 CONFIG 之前的預設接線是腿 i → ID i+1 → bus i/3。
- **終端**：每條匯流排只能有兩個 120 Ω（一端一個）；42D 驅動板自帶 120 Ω、VP230 模組可能也有一顆。三顆一條時中間那顆不該算終端。**桌上實際的終端接法未記錄**（⚠️ 上電前斷電量 CANH–CANL，目標 ≈ 60 Ω，§7）。
- **ID 全域唯一（1–6）**：
  - 插錯匯流排會被 ID 過濾抓到（核心依 CONFIG 判哪個 ID 在哪條，不在的計數），而不是默默驅動錯的腿；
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

## 3. 每條匯流排的預算（500 kbps，三顆）

幀長 47 + 8n bit（含 IFS；n = 資料位元組）：8 位元組 111 bit；位元填充約 +10% → 0.244 ms，2 位元組 0.139 ms。

負載 = 三顆合計（模型量到的，含每幀 10% 填充）；每顆 F5 速率受 C1（每顆每 tick 服務一幀）與下表「bench」欄約束。

| 排程（每顆） | 每顆幀/s | 每條匯流排負載（三顆） | 判定 |
|---|---|---|---|
| **F5 鎖每顆的 tick，3 tick 送 1 + 讀取 100 Hz（採用，[g474-delivery](g474-delivery.md) §0）** | 335 + ~100 | 見 [g474-delivery](g474-delivery.md) §0.1（唯一出處） | bench 量過乾淨的 F5 速率（≤ 400 Hz：TEC 0）；模擬無跳過 |
| F5 鎖 tick，5 tick 送 4 + 讀取（兩顆一條時的設計） | 804 + ~74 | 67% | 模型無跳過；**bench 未驗**：計時器自由跑的 F5 ≥ 600 Hz/顆就 TEC 135–144（即使每條只有一顆） |
| F5 鎖 tick，8 tick 送 7 | 879 + ~60 | 71% | 比 5/4 更熱、spread 沒更好 → 不用 |
| F5 800 Hz 計時器 + 讀取 100 Hz（舊） | 900 | 47%（兩顆）／70%（三顆） | 計時器對 tick 拍頻：參考停 0–3 tick（spread 6.36 ms） |
| F5 1000 Hz + 讀取 100 Hz | 1100 | — | ✗ 超過 C1，馬達端排隊 |

- **瓶頸在馬達與 bench 量到的 F5 速率，不在匯流排**：兩條匯流排各三顆，仍比 1.0 的單條六顆（A8：六顆 F5 = 1.46 ms）鬆一半。換 1 Mbps **沒有收益**，還會踩到 A9 → **維持 500 kbps**。
- 讀取 100 Hz/顆就夠監視（1.0 也是 100 Hz，見 A7）。內容輪流讀：0x31 為主，0x3E/0x3A 穿插（0x3A 是 §6 跳脫判定要的；0x39 韌體沒有用到它的決策，需要時再插）。核心預設走節拍（`fw_cfg.h` `FW_FLAG_EVERY`=5，`fw_reads.c`/`fw_slots.c`）：位置讀固定 1/`read_hz` 的拍，旗標（0x3E、0x3A 輪流）每 5 次位置讀後在自己的空檔問一次，不佔位置的拍；`FW_FLAG_EVERY`=0 的舊輪替（0x31、0x31、0x3E、0x31、0x31、0x3A）只剩編譯期備用，沒有 env 建它。F3 之後的檢查插隊問 0x3A，讀到 0x3A = 0 先問 0x3E。估計速度時用該顆編碼器自己的時間戳（A7）。
- **讀數到主機的速率與延遲**（主機端 `host/session/host.py` `Host.reads`，唯讀）：
  | 量 | 值 | 來源 |
  |---|---|---|
  | 每顆讀取槽 | 100 Hz（10 ms） | 本節排程表（採用列） |
  | 角度讀數（0x31）比例 | 每個讀取槽都是位置讀（節拍 1/`read_hz`＝10 ms）；旗標在自己的空檔、每 5 次位置讀一次 → 位置間隔 ~10 ms | `fw_reads.c`/`fw_slots.c`（`FW_FLAG_EVERY`=5；§5 實測中位 9.94 ms） |
  | 請求到取樣 | 0–1 ms（等下一個驅動 tick 服務） | C1（F5 tick ~1 kHz）；**ASSUMED** 均勻 |
  | 回覆在匯流排上 | 0.24 ms（8 位元組幀） | 本節幀長 |
  | G474 → 主機 | 合計取 2 ms（回覆 + 下一個 USB tick + USB 傳輸） | **ASSUMED**，待實機量 |
  | 時戳 | 每顆讀數帶 G474 自己的時戳，主機經 `host/clock/model.py` 換算 → 年齡已知 | §5、A7 |
  | 量化 | 0x31：每馬達圈 16384 計數（曲柄端 ÷ 減速比 16） | [servo42d-model](servo42d-model.md) §0x35／0x31 |
  ASSUMED 三項是實機上線時要量的（延遲 = 主機收到時刻 − 換算後的 G474 時戳）。
- [`../mechanics.md`](../mechanics.md) §4.2 的「F5 1000 Hz」在這顆馬達上做不到（C1）；800 Hz 與 1000 Hz 的轉矩抖動差多少，要回模擬確認（見 [model K1](servo42d-model.md#8-對-20-的含義n--16-皮帶減速)）。

**時間對齊**：
- 兩條匯流排同時發送，彼此不排隊。同一條上的三顆各依自己的 tick 送（`_start_k` 讓它們的 F5 在 3 tick 的循環裡錯開）。
- 每顆馬達的 tick 相位各自獨立、會漂移（馬達時脈偏差 0.35%），所以每腿命令生效延遲在一個 tick 的範圍內各自不同（模型：擬合的 td − 0.09 … td + 0.90 ms，`hw/drive.py` `BENCH_SERVE`；bench 只看到一個相位，K7）。
- → 腿間偏斜 ≤ ~1.3 ms，無法用同步旗標消除（C3）。**已做 tick 相位對齊**：G474 由讀取回覆估每顆的 tick，F5 對準它送，目標取主機軌跡在該幀保持期間中點的值，偏斜因此被軌跡內插吸收（[g474-delivery](g474-delivery.md)）。

## 4. FDCAN 設定（每個實體相同）

| 項 | 設定 | 理由 |
|---|---|---|
| 格式 | Classic CAN（`FDCAN_FRAME_CLASSIC`）、標準 ID、無 BRS | 42D 只有 classic |
| 位元時序 | 時鐘取自 **HSE**（晶振）。tq = 10 MHz、20 tq：Seg1 15、Seg2 4、**SJW 4** → 取樣點 80%。韌體不寫死：`firmware/g474/core/fw_bittime.c` 依 `board.h` 的 `HSE_VALUE` 選「位元率精確、取樣點最近 80%、tq 數最多」的組合（10 MHz → 上列；DRG ST-10 的 8 MHz → presc 1、16 tq、取樣點 81.25%；Nucleo 的 24 MHz → presc 2、24 tq、取樣點 79.2%；170 MHz 系統時鐘 → presc 17 同上列）；選不到精確組合就停機（不猜） | 與 bench 的 ESP32 `TWAI_TIMING_CONFIG_500KBITS` 相同（已驗證）。容差 ≈ 0.78%，而馬達時脈已偏 +0.35% → **不可用 HSI**（±1%） |
| 濾波 | 標準 ID 範圍 1–6（`FDCAN_FILTER_RANGE`）→ FIFO0；其他與遠端幀拒收。哪個 ID 在這條匯流排由核心依 CONFIG 判（不在的計數、每 256 筆說一次） | 回覆以 ID 對應馬達；範圍濾波讓 CONFIG 改位址免重配硬體 |
| RX | FIFO0 新訊息中斷，在 ISR 內立刻取出（只有 3 格） | 依 C2，每條最多同時 3 個回覆在路上（RX FIFO0 只有 3 格：三顆同時回覆是剛好的極限，ISR 一被擋就溢位），不會溢位；ISR 被長時間擋住就會溢位 |
| TX | **FIFO 模式**（`FDCAN_TX_FIFO_OPERATION`），硬體 FIFO 每條同時最多 1 幀；順序與時刻由派送 ISR 決定（截止時間優先、回覆窗淨空、會遲到就跳過：[g474-delivery](g474-delivery.md) §4.3）；TX 完成中斷讀 TIM2 記每幀結束、TX event FIFO 記 SOF（g474-delivery §3、§4.2） | Queue 模式會依 ID 重排；硬體排隊會讓幀晚到別的 tick |
| 自動重傳 | 開（預設） | 撞幀只來自同 ID，已由 C2 消除；另外加看門狗：一幀卡在 TX 超過 20 ms 就取消（`TXBCR`）並記錄 |
| 錯誤 | 每秒一行 `S`（TEC/REC、RX 遺失、協定錯、仲裁失敗、TX 滿）；匯流排 bus-off／error-passive 與仲裁／協定錯誤各一行 `A`；欄位命名 `tec`/`rec` | lesson A5 |
| 時間戳 | FDCAN 外部時間戳 = TIM3（16 位元、10 MHz，與 TIM2 同源），核心以 TIM2 展開並扣量到的偏移；幀結束 = SOF + `fw_can_bits`（含填充位元與幀間隔的精確線上長度，`firmware/g474/core/fw_canbits.c`，與模型的平均 10% 填充比對過） | g474-delivery §3 要的是「幀結束」不是「中斷時刻」 |
| Bus-off | 清 INIT 自動恢復，計數；恢復後該匯流排靜默 50 ms；10 s 內 ≥3 次 → 全系統 fault | lesson A2 L2；**42D 自己 bus-off 只能斷電**（A3） |

## 5. 排程（主迴圈）

IK、設定點濾波、規劃、安全檢查都在 PC（`host/`，2026-10-17 定案）；G474 只做曲柄角 → F5 與編碼器讀取。PC ↔ G474 的介面＝`host/machine/machine.py`（模擬端 `host/emu/cmachine.py` `CMachine` 跑同一份 C 核心：開機、致能、放開、停止、故障與清除照本節與 §6）：

```
USB 收到（PC 每 tick 一幀，800 Hz）：6 個曲柄角 + 主機時間標籤 → 軌跡（最近三幀的二次式，g474-delivery §2）
派送 ISR（TIM2 比較，每顆自己的 tick）：`PATTERN` 個 tick 中前 `F5N` 個送 F5（現為 3 中 1；acc=0，目標 = 軌跡在該幀保持中點 − LAG，
  乘該腿符號；目標沒變也照送：同時是 0x98 的心跳），其餘是空檔、每隔數個空檔放一次讀取（100 Hz，同匯流排的顆數彼此錯開 2.5 tick）
  未鎖定的驅動器：800 Hz 計時器送軌跡（g474-delivery §4、§4.4）
RX ISR：依 ID 解碼 → SOF 時間戳（FDCAN 外部時間戳）→ 該顆 tick 估計（g474-delivery §3）→ 該顆未回請求 −1
USB 送出（每 tick）：每顆最新的曲柄角（0x31 位置）與各自的時間戳（G474 自己的時鐘；另附送出時刻與 G474 對主機幀的最小偏移，主機以 NTP 的 (下行 − 上行)/2 對時：`host/clock/model.py`；兩邊的「最小偏移」是每秒只升 200 µs 的漏最小值，**新的一端時鐘從 0 起算（主機換 session、G474 重開）時偏移會一次升 >1 s（`FW_PLAY_REBASE`／`ClockModel`），否則舊 epoch 會留數小時**：2026-11-24 實測第二個 session 的 `local(t)` 差 33 s，`Reading.at` 把一顆讀數按它的速率外推 33 s，Enable 當下每條腿被送出幾十度的假目標，`Reading.at` 現在也只外推 `AGE_MAX`＝0.1 s）；速率由主機用每顆自己的兩次讀數與時間戳估（A7；不另讀 0x32，省匯流排預算；host/machine/machine.py `Status`）
```

- **位置讀值的節拍（`FW_FLAG_EVERY`=5 預設，見 §10；環境 `drg_st10_beat` 明確設同一值）**：舊輪替 `ROTATION = {POS,POS,TRIP,POS,POS,EN}` 讓 TRIP／EN 吃掉位置的槽，且每 7 個空檔讀一次（空檔成對，間隔交替 10／11 tick）又被「同匯流排 2.5 tick 讓位」推遲：實機 run100 的位置新值間隔嚴格 12／24 ms 交替（99%）、平均 59.4 Hz、p99 25 ms（`hwc/motor/reads.py` 在共模擬重現：62 Hz、p99 24 ms、std 5.4 ms；同一支也讀真機錄檔：兩邊都走 `hwc/motor/reads.py`，讀值身分 = G474 stamp 變了，不是 `read_t` 變了）。節拍模式：每顆的位置在 G474 時間上固定 1/`read_hz` 的拍（同匯流排三顆彼此錯 1/3 拍、讓位窗 `FW_STAGGER_BEAT` 1.2 tick），在拍後的第一個空檔槽讀（不是「每 n 個空檔」，晚了不追趕）；旗標（0x3E、0x3A 輪流）在兩次位置之間自己的空檔、每 `FW_FLAG_EVERY` 次位置讀一次，不佔位置的拍（`firmware/g474/core/fw_slots.c` `uniform_read`）。共模擬量到：位置間隔 中位 9.94 ms、p99 11.98 ms、std 1.07 ms（舊 5.46）、**100.0 Hz**（舊 62）；匯流排幀率 1559 → 1724/s、線上佔用 35.9% → 39.5%（讀取多了 38%）。剩下的 ~1 ms 是空檔槽只佔 3 tick 中的 2 個，加上驅動器在自己 tick 服務請求（排在 F5 後面晚一 tick）。`FW_BEAT_PATTERNS=n` 把拍設成 n 個 F5 週期整數倍（4 → 83.8 Hz、std 0.6 ms）。旗標讀每 ~100 ms 一次（舊 ~97 ms），follow 看門狗的偵測延遲＝`FW_FOLLOW_WIN`（0.3 s）＋最多一個位置間隔（舊 ≤24 ms → ≤12 ms）。**2026-12-01 讀取只放在 F5 之後的空檔**（`fw_slots.c` `reply_clear`；pattern 3 = 每 3 tick 一個）：F5 前一格空檔的讀取，回覆正好在下一個 F5 該送時才到，F5 依 `fw_reply_hazard`（同 CAN ID）等它，排在同匯流排其他 F5 後面而錯過自己的 tick（模擬機器 2 s 掃描每次 1–5 個晚一 tick，`host/session/delivery.py` 最差 chatter 712，Python 模型沒有這個等待時 320）。改後：沒有 F5 晚到，最差 chatter 回到 ~320；但三顆的 F5 因時脈差（≤ ±0.5 %）每 ~0.3 s 漂進同一 tick，那時讀取槽也同 tick、一個 pattern 只一個，所以讓位窗 `FW_STAGGER_BEAT` 1.2 → 0.9 tick（不同 tick 即可），旗標讀至少離位置讀 2 tick、並讓給到期的同匯流排位置讀（`partner_due`）。模擬機器量到：位置 100 Hz、最舊 12.3 ms（原 24 ms）、間隔 p99 12.1 ms；旗標各 ~8 Hz（原 ~10 Hz）。**實機待燒錄驗證**（讀取節奏與 F5 準時率）。
- **tick 告知在擬合直線上（12-01 實機二分）**：52b161a4 把 tick 告知在視窗殘差的下包絡（NTP 最小值濾波），模擬器的 chatter 好看，但實機每個槽的期限隨之提前：skips 每顆 2–4 → 180–215/s、slips 0.3 → 5–11/s、tx_refused 5.6 → 372/s（四個建置逐一燒錄、致能保持量 health 計數）。已拿掉；現行（直線＋12-01 讀槽）實機 skips 1.6–2/s、slips ~0.1/s、f5_deferred 22.5/s（52744c8e 為 268/s），全速 move 中 skips ~1.2/s、到位 0.05 mm。**教訓**：模擬器沒有派送延遲（ISR／USB 服務），任何改動送達時序的韌體都要在實機看 `health` 的 skips／slips／tx_refused，模擬器的 chatter 不能代替。
- PC 的幀斷了（USB 逾時）：F5 照送最後的目標（保持），**PC 靜默（on 時，沒有任何有效幀）是保持、不是 fault（#945，2026-12-14）**：超過 `FW_USB_QUIET`（250 ms）→ 仍 on、各腿凍結在**量到的位置**（不是最後的命令；一腿讀值過期才留它的命令；播放只外推 `FW_HOLD` 25 ms 後停住），HEALTH 的 `quiet` 尾巴報 `host_quiet`；**TARGET 回來不會結束保持（SC3，#1199）**：保持期間 TARGET 一律拒收（計入 `usb_held`），舊的動作不會續跑；只有主機的 MOTION（0x09，指名 HEALTH `quiet` 的次數）、release 或 stop 結束它，MOTION 之後第一個 TARGET 必須從保持的姿態起步（與它相差不超過一個 TARGET 的步長 `FW_SLEW`×`FW_SLEW_DT`，Stewart 約 9.4° 曲柄），更遠的拒收（計入 `usb_rejected`），之後由限速器走，事件計數；**沒有計時 release（#953，使用者 2026-12-14：遇到本會失敗的問題就保持通電直到修好，免得機器在意外或尷尬的姿態被放開）**：靜默多久都保持，HEALTH `quiet`（`<IBH`：次數、現在 0/1、最長 ms）與 `power.quiet`／`power.why` 顯示；只有明確的 release 指令、驅動器自己的過流／過溫保護、馬達電源失去才會放開。0x98 心跳照送，絕不自動 enable。這是主機當機、拔線、USB 接收卡死時的最後防線；主機自己的偵測更快（見下，50 ms）。不要讓 0x98 心跳跟著停。
- **線上格式**（USB CDC 的位元組流）：`hwc/motor/wire.py` 檔頭是規格，主機（`rtcore/hwc/core/src/wire/`，經 `sp2-daemon`）、模擬的 G474（`host/emu/emulator.py`）與韌體（`firmware/g474/`）共用同一份（`tests/fixtures/wire_frames.json` 是兩邊共用的黃金向量）：COBS 分幀（標準 COBS：滿 254 個非零位元組的 run 後不加 0x01）+ CRC-16/CCITT-FALSE（`binascii.crc_hqx`，check 0x29B1）；向下 TARGET（主機標籤 int64 µs + 6×float32 曲柄角）、POWER（enable/release/stop/clear，回 REPLY：拒絕的理由）、CONFIG（每腿 CAN 位址、方向、圈數：`host/cal/calib.py`）；向上每個 F5 timer tick 一個 STATUS（序號、狀態、驅動狀態、`tgt`/`ack`、fault 文字、韌體原始碼 hash、config CRC、`now`/`off`、六個讀數的時間戳與曲柄角）。PC 這邊斷線時的行為（`stop`，不 `release`）見 architecture.md「實機與模擬機」。

- 讀取跟控制解耦（A7）；**沒有速率檔位**：ON 時鎖定 tick 的驅動器在自己的每個 tick 收 F5（目標沒變也照送），未鎖定的每 `FW_UNLOCKED_EVERY`（3）個 timer tick 一次；讀取固定 `read_hz`＝100 Hz／顆。**USB 的 STATUS** 固定 800 Hz（F5 timer 的每一 tick），任何狀態都一樣。主機以「STATUS 靜默 50 ms（`LINK_TIMEOUT`，= 40 個報告）」判斷斷線並送 `stop`。
- **CONFIG 的選用尾巴（wire rev 2，`fw_config_ref`、`ut_continuity.c`）**：payload 後可再接 `mask u8`＋6×float32 `q_ref`（曲柄 rad，G474 回報的座標，含整圈）：主機上次在靜止時見到每腿的角度。開機還沒讀到的腿，整圈數取離 `q_ref` 最近的（同 reboot 的連續性），不用 CONFIG 圈數的視窗；已有角度或已有自己 `q_ref`（沉默前的記憶）的腿不動。它不在 CRC 內（是下一次開機的提示，不是接線）。mask 點名的值必須有限且在 ±41 圈內，否則整個 CONFIG 被拒（ok=0）、什麼都不改。**現行主機每次 CONFIG 都帶尾巴（#517，參考由主機 `RtMachine._ref` 給，CONFIG 由 sp2-daemon 寫出：`rtcore/hwc/daemon/src/serial_handshake.rs`）**：`last_pose` 的框架（sign、turns）與校準相同時送它的角度，否則送家位置 `-zero`（`Calib.home_crank`）。所以視窗只在「完全沒有參考」的 CONFIG 才決定開機的整圈，現行主機不會送出這種 CONFIG：視窗是校正時那個姿態的整圈，在家位置附近可能錯一圈（實機 2026-12-11：視窗 0、家位置在 −1 圈，腿 5 被錯抬一圈）。選到的整圈與視窗不同時，主控台印 `T <leg> <turn> <window>`，不進故障欄。**rev 1 的韌體會丟掉帶尾巴的幀**：新主機與舊韌體不相容，兩端一起燒。
- **CONFIG 規則**：G474 只在 `off` 或 `booting` 接受 CONFIG（REPLY ok=1）；其他狀態一律 ok=0（含相同內容），不改任何東西。通電的驅動器下改腿↔位址、方向或圈數，下一個 TARGET 會讓某顆曲柄跳 22.5°（一圈）或朝反方向轉。主機因此：先等第一個 STATUS，再依 `state`/`cfg` 判斷；`cfg` 不符且 `off`/`booting` → 才送 CONFIG；`cfg` 不符且已通電 → 拒絕連線並說明（操作員 stop + release，或 G474 斷電重上）；`cfg` 相符 → 不送；連上時發現 `on`/`enabling` → 送 `stop`，絕不接手繼續跑。
  - **暗啟動的前提（#512，馬達電源開關）**：G474 開機時馬達電源開關是關的（PE4 下拉），報 `cfg` 0（`NO_CONFIG`）、狀態 `fault`（motor power off）、驅動器皆 off；此時沒有任何接線在通電下。主機因此只在三條件全成立時不拒絕連線、等電源後送 CONFIG：`cfg == 0`、`fault` 且無驅動器 on、MPWR 查詢回報電源 off（`rtcore/hwc/daemon/src/serial_handshake.rs`）。`cfg` 為 0 而電源開著，或持有其他接線（不論電源），仍照上面的規則拒絕。已開機、`cfg == 0`、驅動器上電態 on 的 booting 也送 CONFIG（`serial_handshake.rs`），因為沒有接線可重對應；持有其他接線的 booting 仍依 Q2 不送。daemon 側的暗啟動測試見 #1561。
- **`qok`（STATUS 尾端，`ack` 之後）**：bit i = 第 i 腿的 q 有效。不安全重啟後 G474 可能不知道真實曲柄位置，那幾腿填 0（驅動器沉默：no-reply fault 時清**沉默過的腿**的 qok——該次 fault 的腿＋當下 misses > 0 的腿；斷電重啟的驅動器 0x31 從 0 重算、舊 c 不再對應曲柄，2026-11-28 實測；健康的腿保留；`fw_q_forget`、`ut_turnpick.c`）；主機視其 q 為未知（NaN），不送任何 TARGET、拒絕 Enable 與（未 force 的）Release。POWER 另有 `reboot`（動作碼 5，payload 多一個腿索引 0–5，只在 off/fault）。
- **驅動器心跳（#412，核心才有；`firmware/g474/core/fw_ping.c`、`ut_ping.c`、`tests/test_realpowerup_emu.py`；2026-12-07 尚未燒進實機）**：G474 是離驅動器最近的一層，所以由它發現驅動器回來，主機不再靠 reboot 探測。沒有曲柄角（`qok`=0）且沒有自己的重啟在跑的腿，在 off／fault 時，離最後聽到它的幀 `FW_PING_PERIOD`（0.5 s）後被問一次版本（`0x40`，boot 已在用的讀取），各腿在 0.5 s 格上錯開 1/6 週期（不會 6 腿同時問）；它是自己的請求種類（`RQ_PING`）：沒回覆**不算漏讀、不放棄計數、不轉 fault**（機器本來就在 off／fault，這裡轉 fault 會把 off 變 fault），也不會比一個週期更快重問；一腿的 boot 已有回覆（booted）或已有曲柄角就不問。聽到該腿任何回覆後 `FW_BACK_WINDOW`（週期＋`FW_NO_REPLY`＋0.05 s）內視為 `back`，在 STATUS 的 `flags` 位元組回報：bit0 仍是 `clearable`，bit1 `FW_ST_PINGS`＝這份韌體有心跳（舊韌體此位為 0，主機據此退回舊的探測），bit2–7＝第 0–5 腿 `back`（位元組長度不變，**純加法**，舊解碼器照讀 bit0）。重啟中的腿（`reboot_mask`）不報（它的 boot 就是復原），拿到曲柄角後不再問也不報。主機（`host/served/realreprobe.py`）只對 `back` 的腿放開再 reboot（開機一直失敗的腿以漸長的間隔繼續試，見 `host/served/reboots.py`），沒有任何腿 `back` 就什麼都不送（舊作法每次看都對 6 腿各送一個沒人回的 reboot，每個吃 0.5 s）；開 session 時多等 `PING_WAIT`（週期＋回覆等待＋0.1 s）收第一份報告；等電源的 `Powerup` 在有心跳時每 `FAST_PERIOD`（0.1 s）看一次（一次看＝讀一個 status）。沒有 `FW_ST_PINGS` 的韌體仍走舊的 reprobe（`tests/test_reprobe.py`）。Python 韌體模型已退役，沒有對應的鏡像核心。
- **開關上電後的開機（2026-12-11；`firmware/g474/core/fw_run.c` `fw_supply`、`firmware/g474/core/fw_boot.c`、`firmware/g474/test/ut_powerup.c`、`tests/test_motor_supply_emu.py`）**：電源由 G474 自己的開關切，所以上電後的復原整段歸韌體，主機只看。app 在開關變化時告訴核心（`fw_app.c` `mpwr_cmd` → `fw_supply`）：
  - **OFF**：核心標記 `unpowered`，所有驅動器狀態作廢（`DV_OFF`、booted／adopted 清零、角度忘掉但留作下次原點的 `q_ref`），狀態 fault「motor power off…」。此後**一幀都不送**（不讀、不心跳、不 F5），`back` 一律 0；POWER 除 Stop 外全拒（"the motor supply is off"）。
  - **SERVO42D 的上電時序（實機量測 2026-12-11，四次上電 × 六顆，800 Hz STATUS 與 console 的 `U` 行；原始紀錄 felix `~/sp2-state/bench/`：`cyc.raw.*`、`p1.raw.*`、`supply-cycle-20261211.jsonl`、`probe-20261211.jsonl`）**，時間從開關 ON 起算：0.79–0.81 s 起匯流排有 ACK、`0x3A` 回 0（首次讀到回應 0.91–0.95 s：20 ms 輪詢；沒回應時每次要等 `FW_NO_REPLY` 0.15 s，所以約 150 ms 才問一次）；1.03 s 起 `0x3A` 回 1（20 ms 輪詢首次讀到為 1.032–1.037 s）；**2.475–2.493 s 驅動器自己的開機才結束（16 筆）**，即首次回報 enable 後 1.44–1.46 s。結束之前 `0x31` 讀到的是原始單圈角度、`0x92` 不生效；結束那一刻它載入上電態並蓋掉之前寫入的東西：計數在軸的現位歸零、重新 enable（先前送的 `F3 0` 當下回 0，之後再問是 1）。所以「回報 enable」不等於開機結束，結束之前不得寫入任何東西。12-11 第一版在首次 enable 就 `F3 0`＋取原點，1.4 s 後原點被驅動器自己蓋掉（`its drive restarted`、`ambiguous`、驅動器在核心以為 off 時其實 enable）。
  - **雲台同款驅動器（2027-01-02）**：供電後 0.90 s 內無回應，`0x3A` 首次回 1 在 1.07 s，開機結束 2.75–2.76 s（首次回 1 後約 1.7 s，比上列 1.44–1.46 s 長，仍在 `FW_UP_READY` 2.0 s 內；兩機供電與接法不同，原因未查）。
  - **ON**：狀態立刻 `booting`（舊 fault 清掉），六腿各自獨立。每腿以 `0x3A` 每 `FW_UP_POLL`（20 ms）輪詢自己的驅動器（`RQ_UP`：沒回不算漏讀），**只問不寫**。等待的終點**以該驅動器自己的回應起算，不以開關時間起算**（`fw_up_end`）：首次回報 enable 後 `FW_UP_READY`（2.0 s；量到 1.46 s 加餘量；開機結束本身在原始角度接近 0 時從匯流排上讀不出來，所以用時間）；有回應但一直不報 enable 的，首次回應後 `FW_UP_HEARD`（2.25 s；量到首次 ACK 到開機結束最長 2.493 − 0.79 = 1.70 s，同樣餘量），之後照失能現況 boot；`FW_MPWR_UP_S`（3 s，量到首次回應 0.91–0.95 s）只管「完全沒回應」的腿：到時改由 boot 自己的 `0x3A` 問，連漏三次＝該腿 no-reply fault，而它任何時候的第一個回應（含 boot 那個 `0x3A` 的回覆）都從那一刻開始等。12-11 第一版用「開關後 3 s 還回 0 就照現況 boot」的絕對截止，供電比別顆晚的驅動器（自己的接頭）會在開機途中被寫入（單元測試重現：首次 enable 在 3.01／3.2／3.5 s 時早寫 10–60 幀）。等待結束時仍 enable（上電態）就送 `F3 0`（`FW_SETTLE` 後由 boot 自己的 `0x3A` 判定，最多 `FW_UP_OFF_TRIES` 3 次，仍 enable 才退回接管）；之後跑完整 boot 取原點。開關 ON 到全腿 `qok` 約 3.2 s。結束＝全腿 `qok`、狀態 `off`；失敗只算在那一腿（`legs [i]: no reply…`），其餘腿照樣完成。等待結束後才回來的腿（接頭後插）不知道它何時開始上電，對 fresh 腿的 POWER reboot：若它先前的等待已結束（開機在等待之後失敗、驅動器之後又自己上電），等待重來一次，從它在這次 reboot 的第一個回應起算；等待還沒結束就接著等。
  - **等待中的 CONFIG**：接線不同的 CONFIG 在等待中照收（fresh 驅動器的 enable 是上電態，不算「握著的驅動器」；先前會被拒並叫人 Release，而 booting 不收 Release）。核心重新初始化時保留開關與等待的時間、fresh 標記與每腿上電前的角度 `q_ref`，**都跟著驅動器（位址）走，不跟腿號**（CONFIG 把兩顆驅動器的位址互換時，原本以腿號保留會讓讀 A 驅動器的腿繼承 B 驅動器已結束的等待而在它上電中途寫入，單元測試重現 10 幀）；`q_ref` 另要方向沒變（座標是編碼器自己的，CONFIG 的圈數只是沒有參考時的視窗）；先前 `q_ref` 會被清掉，原點退回視窗，腿不在視窗那一圈時整圈錯一圈且沒有 fault。這不違反上面的〈CONFIG 規則〉：等待中的驅動器沒有任何一顆在出力，核心也還沒有任何腿的角度。被判為 ambiguous 的腿其標記（`amb`）也跟著保留，只有帶 `q_ref` 尾巴的 CONFIG（主機端 #508）或 G474 重置能解。**off 且各腿已有角度（`qok`）時的 CONFIG（#524，`fw_config.c`、`ut_turnpick.c`）**：位址與方向未變的驅動器保留它的角度（原點取離它現有角度最近的整圈，不取視窗；電流變了它照樣重開機寫入設定）；位址或方向變了的，視窗決定它重開機的原點。CONFIG 的圈數對有角度的腿**不是**重新標號：它只是下一次沒有參考的開機的視窗，與 CRC 一起報告，所以 CRC 相符不代表腿的整圈已變。**整圈的改變只走 ORIGIN**（絕對：腿、整圈）；主機上 ORIGIN 的結果不明（回覆丟失）或校準的圈數被還原（`RtMachine.set_calib`）時，主機把它記為 `link.relabel`，在 G474 off 且各腿有角度、CRC 相符後再送一個 ORIGIN（`rtcore/hwc/daemon/src/serial_handshake.rs` 的 ORIGIN 欠帳），回覆後才清除；未清除前拒絕 Enable（`host/rtclient/machine.py` `power`）。
  - **連續性的適用範圍**：斷電期間曲柄位移 < 0.25 圈馬達軸（曲柄 5.6°）取對；0.25–0.75 圈判為 ambiguous（不給角度、fault）；0.75–1.25 圈（曲柄 16.9–28.1°）會被當成差一整圈而不報錯，之後每隔一圈重複（1.25–1.75 圈 ambiguous、1.75–2.25 圈差兩圈…）。斷電中平台被搬動到這個量級，要靠相機校驗（#514）。實測（模擬器，相機關）：一腿在斷電中實際位移 −0.84 圈（曲柄要求 +1.6 圈，閉鏈拉回），讀回時差整一圈（+1.000），G474 不點名。主機端（host/served/realturn.py）對讀回的腿：有新鮮的相機姿態就核可或拒絕；沒有就標為 unconfirmed，等待中點名該腿並列出出路（新相機姿態；平台在原位時先 Stop 再 landing zero，`Turns.confirm`）。模擬器沒有台上的平台，不設此門檻，維持 keeper 判斷。
  - **`fresh` 不變式**：由自己的開關供電、之後還沒做完一次 boot 的驅動器，只可能處於上電態（enable、靜止），所以就地 `F3 0` 安全、不需主機的 Release（兩次）。`leg_done` 清掉該腿的 `fresh`；對 fresh 腿的 POWER reboot 也因此不要求先失能。
  - **每腿獨立**：`fw_fail` 不再清 `reboot_mask`（12-11 之前任何一腿 fault 會中止所有腿的重啟，於是「先回來的腿開機到一半、後回來的腿上電即 enable → 被接管 → fault → 前者被中止；Release 因有腿未 boot 被拒、reboot 因驅動器 enable 被拒」互鎖，實機紀錄一次上電 4692 個被拒的 release）；各失敗點只清自己那一位。
  - **量測**：每腿等待結束時 console 記一行 `U <腿> <首次回應 ms> <首次 enable ms> <結束 ms> <enable>`（相對開關 ON，−1＝沒有）。`fw log` 只回傳歷史環的最後約 450 bytes，且上電頭 0.8 s 的 TX 取消紀錄（`A` 行）由 CAN 中斷寫入、會蓋掉部分行，所以要在上電後 4 s 內讀、且不保證六行都在；時序的主要證據是 800 Hz STATUS 的原始紀錄（讀回見 `hwc/motor/eventlog.py` `read_raw`，解成事件見 `host/shadow/events.py`）。時間超過 ±2³¹ ms 時夾在邊界（G474 的 long 是 32 位元）。**實機驗證（2026-12-11，`FW_UP_READY` 版；原始紀錄 felix `~/sp2-state/bench/supply-cycle2-20261211.jsonl`、`rawq2-20261211.jsonl`）**：連續 10 次斷電／上電 10 次成功，下指令到全腿 `qok`＋`off` 為 3.13–3.20 s，無重試、無 fault；12 次上電的 800 Hz 紀錄中六腿在 +3.118–3.151 s 取得角度，之後 5 s 內沒有任何一腿變化超過 0.02°；10 次循環前後相機真值與讀值之差變化 ≤ 0.02°。模擬器的驅動器走同一個時序（`hwc/motor/emu/world.py` `UP_ANSWER`／`UP_ENABLE`／`UP_GAP`；每個狀態收哪些幀只有一張表，`hwc/motor/emu/drivelink.py` `TAKES`：無電時全不收、不 ACK，上電途中只回答，寫入的設定與 F5 不留下——後者是未量測的嚴格假設，#522），把 `FW_UP_READY` 改成 0 模擬器同樣開不了機。
  - **防呆**：核心還握著驅動器（drive 非 OFF，或 on／enabling／stopped／clearing）而開關為 OFF 時（驅動器不是經開關供電的機器），MPWR ON 拒絕（"its supply does not come through the switch"）。
  - **重置後的起始（#511／#512，2026-12-12）**：任何重置後馬達電源開關都是關的（PE4 下拉；核心起始即 `unpowered`，狀態 fault「motor power off」），韌體不自己開。主機記住最後一次 `power motor on|off`（`host/safety/supplywant.py`，state 目錄的 `motor_supply.json`）：最後要求 `on` 而讀到 off（任何重置都會如此）時，滿 off-dwell 後由 hub 自己再送 MPWR ON（`host/session/powerverb.py` `restore_supply`，#912）；60 s 內第 4 次起不再送（開電就重置的板子），`power motor on` 重新計數；最後要求 `off` 就維持關閉，等 `power motor on`；沒有記錄視為 `on`（電源平常開著，只有明確下令才關；模擬器每次 hub 啟動都是新機器、沒有記錄），記錄讀不出來則維持關閉；模擬器預設同樣從暗啟動開始；`--powered` 是「開關在開機時已 ON」（核心一個 off-dwell 之前開機、送 MPWR ON、驅動器立即上電完成，`host/emu/board.py` `build`、`switch_on`），所以每個模擬器都是經開關供電，`power motor off|on` 在兩種起始下的作用與台上相同（#594；先前 `--powered` 的驅動器不經開關，`off` 是空操作）。燈走同一機制（#1781）：`light set` 記下所求亮度，G474 重置後由同一個 companion 在 look 時重送。
- **聽得見的證明**：STATUS 帶 `tgt`（已套用的 TARGET 幀數，mod 65536）與 `ack`（最後處理的 POWER/CONFIG seq）。主機送了 TARGET 而 `tgt` 不動（任何狀態）＝ G474 的 USB 接收卡死（deaf），視同斷線：stop、重連、不 enable；POWER 沒收到 REPLY 時，`ack` 區分「它處理了，REPLY 丟了」與「它根本沒聽到」。
- 控制 task 不准 busy-wait（lesson E）。

## 6. 開機與故障

**開機（每顆依序做；馬達保持失能，坐在降落位）**：
1. 掃描：對 ID 1–6 各送 `0x40`（版本），確認每顆在預期的匯流排上（C2 規則下逐顆送）。
   （實機 2026-11-24：版本回覆是 6 位元組 `40 12 01 00 09 crc`；韌體曾照模擬器的 5 位元組等，真驅動器的回覆被當成不相干而重問三次、整機 fault `no reply`，只有關閉狀態的腿會走到這步。已改成 6，`ut_drive.h` 的模擬驅動器同步。）
2. `8C 00 00` → `0x82` 確認 SR_vFOC → `0x83` 電流（**每腿自己的值，來自 CONFIG 的 `current_ma`**，100–3000 mA，校準檔 `<state>/calibration.json`（規則見 `workflow.md`）缺省 3000；改法：改檔案 → Release 到 off → 重連，主機把新 CONFIG 送給 off 的 G474，它重啟開機流程、對每顆讀回 0x83 不同才寫〔RAM，不存 flash〕。CONFIG 帶電流，所以電流是 CRC 的一部分、不必重燒韌體）→ `0x96` PID（每次開機都要下，lesson B）→ `0x95` → `0x9D` → `0x98`（300 ms）→ `0x4A 00`、`0x01 31 00 00`（確保關閉）。4A/9D 依 C4 先讀後寫。**真機韌體一律完整跑這一串**：每個寫入的回覆都檢查（0x83 回 2＝只存在 RAM 也算成功；`0x01` 回 `[01, 31, 1]`），被拒或答錯就 fault（`leg n: setting 0xXX refused (status s)`），機器不會在沒有這些設定的狀況下進入 off。出廠預設是 ack 模式（`8C 01 01`）：每個 F5 之後驅動器自己多送「開始／完成」幀，跟輪詢撞（C2）——所以 `8C 00 00` 排在第一個，在任何會動它的指令（`F3`／`F5`／`0x92`／`0x3D`／`F7`）之前。
3. 讀 `0x35` mod 16384 → 由降落位的已知曲柄窗推出圈數 → 主機原點。
4. `F3 1`（先清落後）→ 等 50 ms 確認 `0x3A` → `0x92` → F5 = 現位（在現位使能，不會跳）→ **檢查行程**（`firmware/g474/core/fw_prove.c`，#341）→ on → min-jerk 回 home。檢查行程：狀態仍是 `enabling`，六根曲柄各自朝自己行程的中央走 `FW_PROVE_DEG` 再回原位，共 `FW_PROVE_T`；途中任一次位置讀值落後目標超過 `FW_PROVE_LAG`，就只對那一條腿重做 F3 0 → F3 1 → `0x92`（其餘腿保持）並從頭再走一次，一次 Enable 最多 `FW_PROVE_TRIES` 次，之後 fault 並點名該腿。從 stopped 或 fault 恢復的 Enable 只有在還有腿沒走完一次檢查時才走。編碼器在馬達上，所以馬達之後的鬆脫（皮帶跳齒、曲柄夾緊鬆動）這個檢查看不到。

**故障**：

| 事件 | 偵測 | 處置 |
|---|---|---|
| 0x9D 跳脫 | 0x3E = 1 或 0x3A = 0 | 其餘五顆 F5 保持現位 → 排除原因 → `0x3D`（不回覆；之後 300 ms 內不送請求）→ 等 1.4 s 自動重新致能 → 座標重同步（model §5）→ 緩慢回 home |
| 驅動器不跟隨 F5（靜默掛起） | F5 目標走了 > `FW_FOLLOW_SPAN`（2 × `FW_FOLLOW_MOVE` ＝ 0.5° 曲柄；原 2.0°：慢速小幅移動下的掛起抓不到）之後 `FW_FOLLOW_WIN`（0.3 s），而該腿視窗內讀數的範圍（最大減最小）未超過 `FW_FOLLOW_MOVE`（0.25°）（`firmware/g474/core/fw_reads.c` `follow_check`；目標不動的凍結不算；原本比的是與視窗第一筆讀數的距離，落後的驅動器跟著來回擺時一直在 ±0.25° 內而被誤判，2026-12-05 五次，#382） | fault `leg N: drive does not follow F5 (reads within … deg for … ms, target moved … deg)`，其餘腿立刻保持；該腿先讀 `0x39`／`0x35`／`0x32`／`0x3E`／`0x34`／`0x90` 再保持（上限 `FW_DIAG_CAP`），摘要附到 fault 文字，全部讀值以 FDIAG 幀送主機（§10）；恢復＝`enable`：韌體只重新致能停止跟隨的那一條腿（F3 0 → F3 1 → 0x92 → F5 現位，其餘腿保持；§6），不必 Release；細節見下「靜默掛起」 |
| 單顆無回應 | 未回請求 150 ms 逾時 ×3 | 視為 fault：其他腿保持；那顆不再收到 F5。它的 0x98 由任何發給它的幀餵（含讀取），所以只是不回覆、仍收得到幀的驅動器保持最後一個 F5、通電不放；什麼都收不到滿 300 ms 它才自己停 |
| 匯流排 bus-off | `PSR.BO` | §4 的恢復程序；如果是馬達端 bus-off → 該顆斷電重上 → 只對該顆重跑開機步驟 2–4（不必重開主控，A4 的根因是座標在主控、已由步驟 3 解決） |
| 主控當機 | — | 六顆都有 0x98，300 ms 內硬停並保持致能 |
| 主控非冷開機重啟（IWDG／軟體／低功耗／NRST） | **開機時對每顆讀 `0x3A`（任何寫入之前）**；RCC_CSR 只進 console 日誌，不作判斷（驅動器的電不隨 MCU 重啟，每種重啟都可能留下致能中的馬達；有電源開關的板子自 #512 起每次重置先斷電，此讀取保護沒有開關的接法 `drives_switched` 為 0，與開關在重置前已 ON 的殘留） | 任一顆回致能 ⇒ 該顆被「接管」：不寫任何設定、**不 `0x92`**，只重下 `0x98`、讀 `0x31`，**讀到位置之後送一個 F7**（煞停在原地，不需座標），**此後永不送 F5**：接管腿的指令座標＝讀數座標再偏一個讀不出來的 Δ（servo42d-model §5），「F5 到讀數」會把它移動 Δ，Release 的 F3 0 於是在 10 ms 後碰到運轉中而被拒（2026-12-04 實機：馬達斷電重上後腿 4 每次 Release 都拒、中間插 Stop 也一樣；模擬器 Δ ≥ 0.05 rad 重現、Δ 0.5 每次 Release 移動 0.51 rad；#329）。它靠自己的參考保持，reboot 的 `0x92` 之後才重新收 F5；其餘腿照常開機；全部做完進 **fault**（`legs [i]: enabled at power-up…`），不是 off。接管腿的 `q` 是相對上電姿勢的相對值，STATUS `qok` 該位元為 0（不是曲柄角），**STATUS 對該腿的 `q`、`t` 報 NaN（無姿態，不報相對值）**；`qok` 未滿時 Enable（從 off 與 stopped）一律拒絕且不送任何幀，ON 中遇到 `qok` 未滿（不可能經 Enable 到達）的 TARGET 是 fault（保持目標）。看門狗 50 ms，由 SysTick（優先級高於所有 ISR）餵：核心的 TIM2 事件（心跳）有前進、且主迴圈沒有連續 400 ms（`BOARD_STARVE_MS`）搶不到 CPU 才餵（任一 ISR 卡死 50 ms 內重啟；主迴圈只是被 ISR 擠得慢 30–400 ms 不重啟，記在 `LOG!` 的 `starved` 計數；主迴圈只睡眠與閃 LED，USB／CAN 都在 ISR） |

**靜默掛起（已知問題，未結；2026-11-25）**：六顆空載驅動器反覆 Enable→2.5 s 串流→Release，約每 35–60 輪有一顆：驅動器仍回 0x3A＝致能、0x3E＝未跳脫，F5 照收，**位置讀數凍結、不施力**。診斷（`leg 5`）：`0x35` 曲柄角＝凍結的 `0x31` 讀數，`0x39` 位置誤差＝讀數−最後一個 F5（內部參考確實跟著 F5），`0x32` 轉速 ≈ 0 ⇒ 驅動器收了參考卻沒出力；CAN 無錯誤、控制幀時序與正常輪相同。凍結出現在串流開始後 0.27–1.92 s、曲柄速度 5–68 °/s、任何方向。**已排除**：F5 速度／加速度／方向、`0x9D` 堵轉保護（關掉仍發生，2/301）、`0x92` 後的 100 ms 靜默、驅動器或腿位置（對調腿與位址，掛起不跟著驅動器走）、1500 rpm 上限（1/201，不足下結論）。**未驗**：驅動器端輸出級關斷但 CAN 無旗標（42D 手冊 12-errors-recovery 列有僅 OLED 的 `Low Voltage`／`Magnet Loss`／`Phase Line`／`Wrong Protect`；CAN 讀不到母線電壓）；風險隨 Enable 次數還是隨運轉時間（長時間 Enable／串流循環，工具已移除）。**處置**：每次 Enable 的檢查行程（§6 第 4 步）在 on 之前就抓出這種腿並只重新致能它；on 之後看門狗在 0.3–0.5 s 內抓到並保持；恢復＝該腿 fault → 保持 → `enable`（韌體只對該腿 F3 0 → F3 1 → 0x92，其餘腿保持；2026-12-21 起，#341；F3 沒被接受就 fault 並點名該腿，`follow_mask` 保留、再 Enable 會再試一次；該腿 F3 1 沒被接受則它已失能，要 Release）；Release → 重新 Enable 仍可用；不要期待串流中自癒。保持時平台可能是歪的；Release 在一般姿態都安全（16:1 齒輪箱的摩擦撐住頂板，頂多微沉，`docs/bringup.md` §4），不需人托住。
**12-01 一次不同樣貌的觸發**（`host.analysis.geomrec`，一次 0.5° 的進場小移動，腿 4）：`read still for 550 ms, target moved 0.5 deg`，但附帶診斷是 `0x39` 誤差 −0.03°、`0x32` −12 rpm、`0x35` −15.35／讀數 −15.33／指令 −15.31，也就是 fault 當下驅動器**有在跟**，與上面的掛起（誤差＝整步、轉速 ≈ 0）不同。原因未查明（可能是短暫掛起後恢復，或讀數路徑停頓）；平台停在傾斜 13.5° 的目標，Release 因傾斜被拒（當時的傾斜守衛；現行 release 沒有姿態守衛，見 `docs/bringup.md` §4）。

**Bench 工具**：`bench/` 目前沒有 G474 專用腳本（已移除）。診斷用 `host.client` 的腳本與動詞、`hwc/motor/linkwatch.py` 的故障現場、`firmware/g474/test/ut_*.c` 與 `tests/test_g474c_*.py`。以下 PlatformIO 環境仍在 `platformio.ini`，用於韌體實驗：
| 環境 | 用途 |
|---|---|
| 環境 `drg_st10_trace`／`_prof`／`_beat` | 全幀飛行記錄器（`TRC!`，1024 筆）／只有 PC 直方圖（`PRF!`）／`FW_FLAG_EVERY=5`（與核心預設相同） |
| 環境 `drg_st10_trace_f5`／`_ctl`（`HAL_TRACE_F5`／`HAL_TRACE_CTL`＋`HAL_TRACE_LIVE`） | 線上飛行記錄器只留 F5 或只留控制幀；`TRC!` 傾印（`hal_trace.c`） |

**主機寫入逾時（2026-11-25 歸因）**：主機 5 ms `WRITE_TIMEOUT` 在串流結尾的 Release 前後逾時，12/12 次（production 與 beat 各 6，交錯）都發生，與韌體版本無關；韌體端 USB 封包處理最壞 0.61 ms（`LOG!` 的 `usb n= max=`，103 k 週期）、主迴圈無 30 ms 餓死 → 不是 USB OUT 被擠壓。原因是主機：`bench.hang_hunt record` 在串流結束後先建 `run`／匯出（numpy／json，持 GIL 數百 ms，直譯器切換間隔恰為 5 ms），寫入的 `select` 回來後等不到 GIL 而逾時。改成先 Release 再建／匯出後 4/4 無逾時（Release 之後 session 關閉時仍有 off 狀態的逾時，無害）。教訓：量測腳本在串流中或剛結束時不要做重計算。串流途中的兩次 production 失聯（Enable 後 19 s、開 session 後 11 s）：失聯當下 G474 仍回報 `on`（無韌體保護、USB 封包處理 ≤2.1 ms、主迴圈餓死 0）→ 主機執行緒被排擠（felix 當時有別的工作）；之後 26 次 100 s 串流（Release 先於匯出、停頓修正韌體）0 次失聯。daemon 端沒有 GIL（`serial-io` 與 `rt-tick` 是 `rtcore/hwc/daemon/src/serial_io.rs` 與 `rt_loop.rs` 內的 Rust 執行緒），host 端的 `RtRunner` 仍在 Python 行程內，所以量測腳本在串流中／剛結束時仍不做這類重計算（numpy `tolist`、`json.dump` 會占住 GIL）。

**第三顆的讀數停頓（已結案；2026-11-26）**：100 s 串流中，每條匯流排上第三顆（腿 2、腿 5）偶有 70–240 ms 的位置讀數停頓（腿 5 每 100 s 約 6–11 次），腿 0、1、3、4 沒有；跟匯流排位置走、不跟驅動器（legmap 對調後仍在腿 5／2）。**根因（`LOG!` 每腿的 `stalls／worst／wait／rt／unl_ticks／old／ref` 分解實測）**：停頓的 `wait`＝整段間隔、`rt`≈1 ms → 不是匯流排或驅動器慢，是**排程器沒問**。所有腿都有 19–42 % 的 ON 時間 tick 擬合未鎖定（`unl_ticks`），未鎖定又沒有鎖定夥伴帶讀的腿改在 F5 計時器的自有 slot 讀（每 `every` 個 tick、固定落在 F5 樣式的同一相位）；那個相位剛好是 CAN TX FIFO（3 深）滿的時刻，`fw_request_frame` 被 `tx_full` 拒收（腿 5：135 次 slot 中 75 次因 FIFO 滿被拒），下次又要等整個 `every`，同相位再被拒 → 相位鎖死的餓死，100 ms 以上。**修法**：①被 FIFO 拒收的讀取下個計時器 tick 就重問（`leg.retry`，`fw_slots`）；②位置讀數老於 `FW_READ_MAX`（30 ms）的腿，不再只靠夥伴空檔帶讀、也走計時器 slot。實測 3×100 s：stalls 0（修前腿 5 8–33、腿 2 3–25）。**契約**：`firmware/g474/test/ut_read_age.c`（開機 ON，逐腿讓埠在該腿 slot 的相位拒收，要求任一腿位置年齡 < `FW_READ_MAX`＋15 ms；拿掉重問時 4 條腿餓死 1.5 s，測試失敗）。C 單元測試是契約；機器層級的重現是 `tests/test_emu_fifo.py`（emulated 機器：深度 3 的 FIFO、TX 完成回報、拒收的幀不送；拿掉修法的突變建置在腿 2、5 餓死 80–110 ms／60 s，有修法 < 45 ms）。**tick 擬合為何常未鎖定（`LOG!` 的 `err_us` 直方圖實測）**：每顆驅動器的 tick 取樣誤差（對擬合）只有約 50 % 小於 20 µs、約 25 % 在 20–50 µs、1–2 % ≥ 200 µs（= `FW_LOST`·P → 重啟，約 125 樣本／s × 1.5 % ≈ 1–2 次／s）；鎖定要連續 `FW_LOCK_N`（6）個 < `FW_LOCK_ERR`（20 µs）的樣本，機率 ≈ 0.5⁶ ≈ 1.6 %／次嘗試，所以鎖定多靠運氣、不是驅動器壞。σ 約 50 µs 是真驅動器回覆時刻的抖動；20 µs 門檻是理想驅動器模型的數字。**未改**：`FW_LOST`；現在讀取年齡已有上限（上述契約），未鎖定只多花 CPU 與讀取時機不整齊，不再是安全或停頓問題。**實測候選已成預設**（50 µs 現為 `fw_cfg.h` `FW_LOCK_ERR` 預設；當時的候選環境 `drg_st10_lock50` 已刪。量測：3×100 s 皆 clean，TEC／REC 0、停頓 0、讀取 100 Hz 不變，F5 對齊沒有可見惡化；交錯 A/B 各 2 次 100 s：讀值對指令的殘差 RMS 0.040°（lock50）對 0.044–0.045°（production），延遲同為 6 ms）：未鎖定 tick 比例從 19–42 % 降到 8–20 %，重啟次數（≥200 µs 的離群樣本造成）不變。
**重啟的線上記錄（已結案；當時用已刪的環境 `drg_st10_trace_restart` 記錄，3 次 20 s 皆停在一次擬合重啟，`bench.fwlog --word TRC!`）**：重啟前 10 ms 裡，同一條匯流排的三顆驅動器的 F5 成串貼在一起（約 0.26 ms 間隔，每 3.2 ms 一串，bus 1 的 id 4／5／6），位置讀取的回覆（例：id 6 的 0x31）在串後約 1.2 ms 才到。這支持「回覆時刻受剛收到的 F5 串影響、偏離擬合 ≥200 µs」的假說，4 份傾印的對照（每份取凍結前最後一個 0x31 回覆＝觸發重啟者，對比同份其餘 25–28 個回覆）：觸發者的「請求→回覆」延遲 1185／951／988／1138 µs，對照組中位數 805–916、p90 997–1024 µs；前 3 ms 同匯流排的 F5 數 4／3／3／2，對照組平均 2.2–2.7。**結論（n=16，後 12 份各 20 s 傾印）**：觸發者的延遲偏離同份中位數的幅度 8–514 µs（12 份中 9 份 >130 µs，且**兩邊都有**：377、625 µs 偏早，1212、1308 µs 偏晚），對照組 p90−中位數僅 100–150 µs；前 3 ms 的 F5 數觸發者平均 2.5 對照組平均 2.5，**與 F5 無關**（前 4 份的偏高是雜訊）。所以重啟的樣本是驅動器回覆延遲分佈的兩側尾巴（≈ 1–2 %／樣本），不是 `fw_start_k` 的 F5 相位、也不是匯流排忙；驅動器自己的回覆延遲抖動比 20 µs 鎖定窗大一個量級。要再降重啟只能放寬 `FW_LOST`／鎖定窗或接受。
**延遲抖動隨前面的 F5 數而變（16 份傾印合併，450 個 0x31 回覆；請求前 3 ms 同匯流排的 F5 數 → 請求到回覆的延遲）**：1 個 → 中位數 608 µs、std 272；2 個 → 832、312（p5 185 µs）；3 個 → 907、188；≥4 個 → 916、182。F5 少（驅動器較閒）時回覆偏早且散得更開（p5 只 185–289 µs），F5 多時穩定在 ≈ 900 µs、散 ≈ 185 µs：驅動器的回覆延遲跟它前面的處理負載有關，不是固定值加雜訊；兩種狀態下 std 都 ≥ 180 µs ≫ 20 µs 鎖定窗，所以 tick 取樣誤差靠放窄的門檻解不掉，只能放寬或把這些樣本當離群。（n 偏小的是 1 個 F5 的組，n=10。）

**接管之後（`qok` 未滿的機器；`fw_stop`／`fw_reboot`，測試 `ut_stop.c`、`ut_reboot.c`、`test_g474c_safety.py`）**：
- 接管腿的曲柄角在韌體裡是**不可知**的（驅動器的座標原點是舊韌體最後一次 `0x92` 的姿勢，已隨 RAM 消失；`0x35` 只給單圈）。所以沒有「韌體自己慢慢降下來」這條路：下降要有絕對參考，那是 wire 上沒有的訊息。可走的路是：**Stop**（F7 煞停並保持）→ **Release**（任何姿態一次就生效，不需人托住）→ **reboot** 逐腿 → Enable。
- **Stop**：booting 中有驅動器在跑（接管腿）也收；送給每一顆「是或可能致能」的腿（`DV_ON` 或接管）；它的 bus 當下收不下（bus-off 恢復的 53 ms、TX FIFO 滿）就排在核心的控制幀佇列等（`fw_ctl.c`：0x92／F3／F7／0x3D 一律不丟，每條 bus 內依序，F5 不超車同一顆待送的控制幀），STATUS 文字寫 `stop: F7 not yet on the wire for legs [..]` 直到真的送出；bus-off／取消時 FIFO 裡的 F7 由核心重送、0x92 遺失是 fault（`fw_tx_lost`）。fault 時佇列裡還沒送的 F3 1 一律丟掉（fault 之後什麼都不會自己致能）。
- **Release**：任何姿態、`qok` 是多少都一次執行（使用者 2026-12-12：下沉沒關係，上電就恢復；#678。此前的「未知高度要 10 s 內再按一次」已拿掉，2026-12-13 之前燒的 G474 仍會要兩次，主機 `_release_confirmed` 照樣處理）。boot 失敗（沒有原點）的 fault 仍拒絕 Release（先 reboot 那些腿或重新上電）。
- **沒有位置就沒有 F5**：接管腿的 `target` = NaN、`drive` 到 `0x31` 回覆才是 ON；`fw_f5_all`／`fw_stream` 一律略過無目標的腿（不送 counts = 0），腿在 `0x3A` 之後失聲只會走到 boot 逾時 fault，一幀 F5 都不送（`ut_stop.c` `an_adopted_leg_that_goes_silent_after_0x3a_gets_no_f5_ever`）。
- 主控台：`power reboot <leg 0-5>`（`host/served/realsession.py`）。
- **reboot**（POWER action 5 + 腿號）：只在 off／fault；該腿必須失能（drive 非 ON、0x3A = 0）且 `qok` = 0（接管後放開的腿，或 boot 失敗的腿；已知的曲柄角不會被再從降落位取一次）；只對那一顆重跑 boot（0x3A → 設定 → 0x35 原點 → 0x92），不送任何幀給別的驅動器，其他接管腿照舊靠自己的參考保持；回覆 ok=1 只表示「開始」，證明是該腿的 `qok` 位元在 STATUS 升起、`ack` 是它的 seq。原點 = 0x35 殘差 + 整圈數：有 `q_ref`（該腿**第一次放棄讀值時**的 q——之後兩次放棄之間的回覆可能已是重啟後的 0x31，不覆寫；該腿 1 s 無放棄即放掉——在 no-reply fault 轉成 `q_ref`；或 CONFIG 尾巴給的）就取離它最近的整圈；殘差離每個整圈都超過 **¼ 圈**（5.6°）＝模糊：不給角度（qok 0、不送 0x92）、fault「leg i ambiguous: Δ… from the last angle」，再 reboot 仍拒，直到 CONFIG 尾巴給該腿 `q_ref`（主機以視覺背書，蓋掉它自己的）。連續性選的整圈與 CONFIG 視窗不同時，fault 文字說「leg i: turn k by continuity, window k′」，HEALTH 回報（見 §11.2）。`turns`／CONFIG CRC 不因此改（主機重送舊 CONFIG 才不會重開機回視窗）；主機要採用就送 ORIGIN。沒有參考（MCU 重啟、接管）才取 CONFIG 的圈數，只在離校準姿態不到半圈時正確。操作：Release、reboot 那幾腿（別動平台才能用連續性選整圈）。重跑中任何 fault 停掉它（同 boot）；找到它又致能（0x3A = 1）→ 重新接管並進 fault。
- **讀數新鮮度**（`FW_READ_FRESH` 0.1 s）：Enable（含從 stopped 恢復）、Release／Enable 的「已靜止」判斷、Clear 後的 `0x92` 重同步都只用 0.1 s 內的位置讀數，否則拒絕並指名腿；**fault 的保持目標對有新讀數的腿用讀數、對不再回答的腿保留它手上的指令**（不是舊讀數）。沉默的腿 3×150 ms 後 fault（STATUS 文字），回來說話也不會自己 enable／release／resume。

## 7. 接線檢查（上電前）

**板子：DRG ST-10 STM32G474VET6 V1.1**（Makerbase／GenBotter，8 MHz 晶振，USB-C 直連 PA11/PA12，無原理圖；`machines/stewart/board.h` 是唯一真相）。排針絲印 → VP230：

| 核心 bus | FDCAN | TX → VP230 D | RX ← VP230 R | 馬達 |
|---|---|---|---|---|
| 0 | FDCAN2 | B6（PB6） | B5（PB5） | ID1、ID2、ID3 |
| 1 | FDCAN1 | D1（PD1） | D0（PD0） | ID4、ID5、ID6 |
| — | FDCAN3 | B4（PB4） | B3（PB3） | 不接 |

FDCAN1 不用 PB8/PB9：LQFP100 的 PB8 是 BOOT0（J3 跳線，排針沒引出），PA11/PA12 是 USB。VP230 VCC 接板子 3V3。console USART2 在 A2（TX）/A3（RX），要外接 USB-UART。**ESP32-C3 連線（`firmware/esp32c3-link`，2026-12-04）：USART3 B10（TX）→ ESP GPIO4、B11（RX）← ESP GPIO10，1 Mbaud 8N1（`board.h` `BOARD_AUX_BAUD`；G474 以 DMA 環形緩衝收、每個 tick 事件取走），共地；實測（2026-12-04，靜止、馬達上電）115200／1 M／2 Mbaud 皆跑滿線路（11.5／100／200 kB/s）且 0 壞行、0 UART 錯誤、0 漏行，CAN TEC／REC 0、6 顆驅動器讀取全有回應；ESP 每 20 ms 送 `$ESP,<seq>,<up_ms>*HH`、G474 每秒回 `$G474,<seq>*HH`（NMEA 0183 校驗，解析器 `firmware/common/nmea_line.h` 兩端共用）；G474 把位元組、好／壞行、UART 錯誤、漏行、最後 seq、距上次好行 ms 放進 HEALTH 的 aux 尾段（`firmware/g474/core/fw_aux.c`）。**通道**：主機 `esp send <行>`（`host/machine/espaux.py`）→ USB 的 AUX 幀 → G474 不解讀、加上 `$…*HH` 轉給 ESP（佇列滿、無連線、含 `$`／`*` 或非可列印字元則 REPLY 拒絕並說明）；ESP 送來的非心跳行 → AUXLINE 幀上傳（帶 G474 的計數，主機以跳號計遺失）；行本體最長 60 字元（`FW_AUX_TEXT`）；ESP 指令（`ping`、`status`、`rate`、`pad`、`info`、`reboot`、`imu`（MPU6050：SDA GPIO0、SCL GPIO21，單次／`imu <hz>` 串流／`imu cfg <a> <g> <dlpf> [<adlpf>]` 量程與濾波（第四字是加速度計自己的濾波 A_DLPF_CFG，暫存器 0x1D；不給就不寫，6050 沒有這個暫存器）／`imu avg <n>`（每 n 次讀取平均成一行，時間戳取窗口中點；**預設 5**（使用者 2026-12-12：ESP 內部 1 kHz 讀取、200 Hz 輸出給 G474）；每秒讀取數 ＝ 速率 × n，最多 1000，所以 `imu 200` 讀 1 kHz；`imu 0` 把 n 放回預設；`imu avg 1` 每次讀取一行）／`imu id`）、`i2c scan`、`ota …`；`baud` 只限 USB）見 `firmware/esp32c3-link/src/main.cpp`；**散熱風扇**（在 G474，使用者 2026-12-07：「硬體佈線的關係我會希望把它弄在 G474」；歷史：G474 bridge 映像的 `f <pm>`，閘在 PC7，LR7843 低側開關，bridge 映像與主機工具隨 commit `02a910e09` 移除；同日曾短暫放在 ESP32-C3 的 `fan [pm]`，已刪）：閘接 **PC7**（排針 C7，LQFP100），腳位與計時器見 `board.h` `BOARD_FAN_*`：**TIM8_CH2（AF4）、25 kHz**（170 MHz／6800，ARR 6799，精確；DS12288 Rev 6 Table 13 port C 列 PC7：AF2 TIM3_CH2、AF3 HRTIM1_FLT5、AF4 TIM8_CH2）。**不用 TIM3_CH2（AF2）**：TIM3 是 FDCAN 的外部時間戳計數器（`hal_time.c`，16 位元自由跑、10 MHz，`hal_ts_to_s` 讀它；25 kHz 週期會讓它每 40 µs 溢位，CAN 時間戳與 tick 擬合全毀），TIM2 是核心時鐘，兩者一個暫存器都不碰（`firmware/g474/test/ut_pwm_hal.c` 用模擬暫存器區塊逐位元組比對，`tests/test_fw_pins.py` 靜態檢查）。啟動順序（`firmware/g474/src/hal_pwm.c`）：輸出閂先寫低、腳位設為推挽輸出再寫低 → TIM8 以占空 0 設好並啟動、`BDTR.MOE` 開 → 最後才把腳位切到 AF4（此時 CCR2 = 0，計時器驅動它為低）：從重置到風扇第一個占空，PC7 不曾被驅動為高；韌體啟動前（ROM／DFU 階段、`HAL_Init` 前）腳位是浮接輸入，**建議閘到地加 10 kΩ 下拉**。邏輯全在 C 核心（`firmware/g474/core/fw_fan.c`，模擬器跑同一份）：線上 `level`（0–1000，運轉窗口的千分比）→ 0 關、其餘占空 110–180 ‰（2026-11-14 實測：低於 11 % 不轉、約 18 % 飽和；`machines/stewart/machine.h` `FW_FAN_*`），從關起動到低於 160 ‰ 的目標先以 160 跑 1 s（低於約 15 % 只能維持已轉起來的轉速）；STATUS tick 檢查踢腳結束並呼叫 port 的 `fan_pwm`（`hal_fan_pwm` 寫 `TIM8->CCR2`）。線上（`hwc/motor/wire.py`，純加法）：下行 `0x06 FAN`（seq u16、level u16，0xFFFF＝只問）→ 上行 `0x85 FANST`（seq、level、pm＝該 level 的占空、duty＝腳位現值〔踢腳期間為 160〕、kick）；level 超出範圍回 REPLY ok=0 且不改狀態；**能力位元**：HEALTH 多一個尾段（level、pm、duty、kick，7 bytes，接在 aux 尾段後），有風扇的韌體才送、舊韌體沒有（`HealthMsg.fan = None`），STATUS 不動（`flags` 已被 #412 的 bit 1 與逐腿 bit 2–7 用滿）。主機動詞 `fan.set`（頁面 level 0–1，乘 1000 送出，0 關）與 `fan.get`（`host/machine/fan.py`；控制頁的 Fan 卡顯示的是 FANST 的答覆，舊韌體回「no fan command」）；模擬中風扇只有狀態、沒有物理效果。風扇不是安全裝置：任何機器狀態都收，重置後為關，連結斷了維持原狀。**接線**：風扇閘原本就在 PC7，不需改線（ESP32-C3 GPIO5 的那個暫時方案作廢）；**未燒錄、未上板**，燒錄前先走「Recoverable before flashing」。**燈**（使用者 2026-12-13 接線：MOSFET 控制、裝在鏡頭旁同向朝上照）：閘接 **PE3**＝TIM20_CH2（AF6；ST STM32_open_pin_data），**2 kHz** PWM（`board.h` `BOARD_LIGHT_*`，`firmware/g474/src/hal_pwm.c`，與風扇同一套先拉低再交給計時器的啟動順序）；線上 `0x08 LIGHT`（seq、level 0–1000 ‰，0xFFFF＝只問）→ `0x87 LIGHTST`，超出範圍回 REPLY ok=0；重置後為關。主機記住最後一次 `light set` 的亮度（`host/safety/lampwant.py`，state 目錄的 `lamp.json`；沒有記錄視為 1.0、記錄讀不出來則不自己送，與 motor supply 同一規則），G474 重置後板子讀到的 LIGHTST 與所記不同時，power-up companion（`host/served/realpowerup.py`）在每一次 look 時重送所記亮度（#1781）。主機 `light set LEVEL`／`light get`（`host/machine/light.py`），控制頁在 Fan & lamp 卡。2 kHz 是起始值：既有錄影 `lamp-1797112524`（90 fps、自動曝光、一個中間亮度的穩態）量到畫面平均 109.6 ± 0.03 灰階、每列時間標準差 0.12 灰階（＝感測器雜訊），沒有條紋；只量過這一個亮度，其他占空的亮度曲線與條紋沒有量過（校正用全亮，沒有 PWM）；畫面看得到條紋才改頻率（下一步 25 kHz，與風扇同型閘）。**ESP 韌體經通道更新**：`esp flash <firmware.bin>`（`host/machine/espota.py` ↔ ESP `src/ota.cpp`）寫進另一個 app 槽（每行 39 bytes、以 ESP 的 `K<offset>` 回報滑動視窗，漏行從最後的 K 重送），結尾 MD5＋映像檢查，重開後主機要經 G474 收到新映像的 `info`（ELF 雜湊相符）才送 `ota confirm`；60 s 內沒確認或開機即重置，bootloader 自動退回舊映像（不需人、不需 USB）；第一次要有這功能的映像仍須 USB 燒一次；**實測（2026-12-04，經 ESP 的 USB 跑同一套主機程式碼）**：341 KB 9.2 s 寫進 app1 並確認；開機即當機的映像立刻退回（reset=4 panic）、開機即卡住的映像 60 s 後退回（reset=3），兩者皆回到原映像、不需人；接上的 IMU 模組 WHO_AM_I＝0x72（非 0x68，MPU-6500 系相容晶片，暫存器 0x3B–0x48 相同），量程切換比例實測 2.000／8.001，靜置 |a|＝0.897 g（三種量程一致，未做六面校正，靈敏度或偏移待定），陀螺 x 偏移約 4.9 °/s；模擬器的 G474 沒有 ESP，回「no ESP link on this machine」。****IMU：GY-9255（MPU-9255）接 3V3／GND／C8＝PC8＝I2C3 SCL／C9＝PC9＝I2C3 SDA（AF8），其餘腳位不接**（模組自帶上拉，AD0 低＝0x68，探測也試 0x69）；已移除的 IMU bridge 韌體（正式韌體沒有 IMU 讀取）曾 100 Hz 輸出 `M <t_us> ax ay az gx gy gz`（原始值，±4 g／±500 dps），啟動失敗每 2 s 重試並印 `E imu scl=… sda=…`（兩者皆 0＝沒有上拉＝模組未供電或沒接上）。磁力計（AK8963）尚未讀。LED1＝PC0（出廠示範程式反組譯得出，也引到排針 C0）。燒錄走 USB DFU、不動跳線（J3 常駐 BT0–GND）：`sh firmware/g474/flash.sh <firmware.bin>` 對執行中的 bridge 送 `U` 進 ROM DFU、寫入後自動跑起來（實測 6.4 s；`main` 開頭設 `SCB->VTOR`，因 DFU leave 是直接跳入、系統記憶體仍映射在 0）；正式韌體同樣免跳線：連結上寫 `DFU!\n`（只在 off／fault／booting 接受；晶片以備份暫存器 TAMP BKP0R 的魔術字重置，`main` 一開始就跳進 ROM，看門狗尚未啟動），`flash.sh` 兩個字都送；正式韌體另收 `LOG!\n`，把主控台最近 1.5 KB（S／A／X 行：TEC、錯誤、被放棄的請求）以文字吐在 USB 上，沒接除錯 UART 也看得到（先關掉 realsession 再用 pyserial 讀）；`LOG!` 另吐 `N`（上次開機的原因：HardFault 的 pc/lr/CFSR，或 **STALL**＝主迴圈 30 ms 沒轉時 SysTick 記下的 pc/lr/作用中 IRQ、核心下次喚醒、tick／rx 事件的平均與最大週期數、最後三個 CAN 幀，存在 TAMP 備份暫存器，看門狗重置後仍在）、`M`、`P`（即時的事件處理週期統計）。**2026-11-24 實測的瓶頸與修法**：Enable 後 6 腿找 tick 時 rx 約 2000 幀/s，原本每幀 55 k 週期（tick 擬合 `fw_tick_sample` 軟體雙精度，每次重掃 128 筆視窗約 1000 週期 × 視窗長度）＋ tick 事件 41 k 週期 × 838/s ＞ 70% CPU，主迴圈餓死 ≥150 ms，看門狗重置、驅動器隨之變聾（需斷 24 V）。修法（皆位元不變）：①擬合改 O(1) 累加和（`fw_tick.c`，每 4096 個 tick 以儲存的樣本重建一次）；②視窗改環狀緩衝（newlib-nano 的 `memmove` 逐位元組，搬 2 KB 每筆約 13 k 週期）；③狀態幀 CRC 改查表（位元式迴圈約佔該幀成本一半）；④核心改 `-O2`。實測 rx 55 k→27 k 週期、Enable 不再重置（busy 約 455‰）。剩餘大頭：每 tick 一幀 STATUS（約 15 k 週期）與 `fw_reply_tick` 的 span 掃描；再要降就評估 float32 或雙精度 FPU 的 MCU（§8 項 2）。**第二輪（同日，位元不變）**：①排程器與軟體雙精度（`core/fw_*.o`、libgcc `_arm_/_aeabi_/_dvmd_`、libm `nearbyint`）經 `link.ld` 放進 `.data` 從 RAM 執行（flash 在 170 MHz 要 8 個等待週期；`link.ld` 是原廠腳本把 `.data` 移到 `.text` 之前，改動後要刪 `.pio/build/*/firmware.elf` 才會重連結）；②`isnan/isfinite` 與熱路徑上的 `< <= > >=` 改以 IEEE 位元比較（`fw_cfg.h` `fw_ord`/`fw_lt…`，軟體比較每次數十週期）；③`FW_FT` 長度表與 `frame_end` 的位元時間表預算（軟體除法 650 週期，原每事件約 10 次）。實測 busy 約 100% → 28%，tick 事件 83 k → 38 k 週期（量測用的 `--wrap` 計數器本身會灌水一倍，量時要拿掉）。**Enable 後驅動器變聾的真因**：鎖定前的驅動器每個 F5 計時器 tick（800 Hz）各收一個 F5，離驅動器自己的 tick 沒對齊，超過約 600 Hz 驅動器韌體卡死（CAN 硬體仍回 ACK，所以 TEC = 0、無協定錯誤，但不再回覆，要斷 24 V）→ 未鎖定的驅動器改每 `FW_UNLOCKED_EVERY`（3）個 tick 才一個 F5、依腿錯開（約 267 Hz）。**讀取請求被 TX FIFO 拒收**（FIFO 僅 3 深，`tx_full`）原本照樣記成「已問」，連 3 次無回覆就假報「no reply 3×150 ms」fault；現在 `fw_request_frame` 被拒就還原、下個 slot 重問。**Enable 瞬間馬達突然動一下（2026-11-24 查明）**：①順序改成 `F3 1`（所有腿）→ 等 `FW_SETTLE` 50 ms 並確認每顆 `0x3A`=1 → 每顆 `0x92` → F5 = 現位（`fw_steps.c enabled_step`）。理由：失能的驅動器會累積落後（`0x39` 殘差，實測某顆 −4094，約 29° 馬達軸），`0x92` 只在 `0x39≈0` 才正確（servo42d-model §5），先 `0x92` 再 `F3 1`，之後的絕對 F5 整體偏 −0x39；`F3 1` 先清落後，實測讀數座標（`0x31`）不跳、`0x39` 回到約 0，之後 `0x92`＋F5(0) 馬達軸不動（bridge 韌體對 `0x39`＝−4094 的第 6 顆驗證，`0x35` 變化 4 計數）。②**板上看到的其餘「突然動」是主機端的目標**：腿沒接上時主機的位姿（FK）無意義，Enable 轉進 on 的那個 tick，`Host.tick`（`host/session/host.py`）用 FK 位姿＋trim 反解 IK 出來的曲柄角可跟讀到的 `q` 差 2–5°（有時 IK 換枝出現 ±50° 的一個 TARGET），於是差到的腿被真的驅動（`cyc2.jsonl`：TARGET 與 q 不同的 4 條腿正是動了 2.7–5.9° 的 4 條，目標與 q 相同的 2 條動 <0.05°）；新開機後第一個 session 的 6 次 Enable／Release 循環則 6 條腿全部 <0.2°。韌體這側沒有再看到 Enable 的突動。裝腿前要處理的是主機：關節空間的 Hold（不經 FK／IK／trim）或 Enable 前檢查 IK(FK(q)) ≈ q。板上沒有可回應這些字的韌體時才用 J3 跳 BT0–3V3＋RST。
- 斷電量每條匯流排 CANH–CANL ≈ **60 Ω**（只有兩端各一個 120 Ω；三顆一條時中間那顆的終端要拆）。量到約 40 Ω 表示三個終端並聯。bench 的單顆接法（VP230 + 一顆 42D）本來就是 60 Ω，所以那組模組不必拆。
- VP230 的 Rs 接 GND（高速）；3.3 V 供電，與 G474 共地；馬達 24 V 的地也要跟控制器共地（非隔離）。
- CANH/CANL 用絞線，GND 隨線走（1.0 的經驗：20 cm 杜邦線在 500k 沒問題，A6）。

## 8. 韌體實作（`firmware/g474/`）與 bench 清單

**結構**：`core/` 是純 C（無 HAL）：G474 的韌體核心（播放、tick 擬合、EDF 派送、讀取、開機、電源、匯流排錯誤；E4 起也是模擬機器 `host/emu/cmachine.py` 的韌體）＋ `fw_wire`（[`hwc/motor/wire.py`](../../hwc/motor/wire.py) 的格式）＋ `fw_app`（USB 位元組 ↔ 核心）；`src/` 是 ST HAL 的接線（FDCAN×2（FDCAN2、FDCAN1）、TIM2/TIM3、TIM8（風扇 PWM）、USB CDC、USART2、IWDG），全部 ISR 同一個 NVIC 優先級（核心不需鎖）；**板子相關的東西全在 `firmware/g474/machines/stewart/board.h`**（DRG ST-10 STM32G474VET6，§7）。

| 指令 | 作用 |
|---|---|
| `npm run fw:test` | C 單元測試（`make -C firmware/g474 test`；`build/stewart/fwtest` 最後一行印出檢查數）＋ G474 的 pytest（`tests/test_g474c_*.py` 全部）。排隊形式：`jobdesk fw-test`（C 單元測試）、`jobdesk test tests/test_g474c_*.py` |
| `npm run fw:build` | PlatformIO 編譯 `firmware/g474/platformio.ini` 的每個 env（`tools/fw-build.sh`；Flash／RAM 用量看建置輸出） |
| `sh tools/fw-flash.sh <image>` | **目前不可燒從 main 建的韌體**：Enable 的確認行程（#341）要先由 REAL 的黏腿試驗證實「只對卡住的那條腿送 F3 0、F3 1 就能救回」；在那之前只燒 `0xCE51D5CC`（felix 的 `~/sp2-state/fw-flash/drg_st10-0xCE51D5CC.bin`）。REAL 的黏腿試驗通過後刪掉這句（#341）。燒錄只走這一條（#938）：settle、停 hub、燒、起 hub，並以 `<image>.fw_id` 驗映像（#1564）；用法與續燒在檔頭。`firmware/g474/flash.sh` 是它呼叫的 DFU 寫入器 |

**建置工具鏈（釘版，issue #168）**：PlatformIO Core **6.1.19**，由 `tools/pio.sh` 經 `uvx --from platformio==6.1.19 pio` 執行（不再用 `~/.platformio/penv`）；平台 `ststm32@20.0.0`，框架 `framework-stm32cubeg4@1.6.3`，編譯器 `toolchain-gccarmnoneeabi@1.70201.0`（三者在 `firmware/g474/platformio.ini` 的 `platform`／`platform_packages` 釘死）。升版：改 `tools/pio.sh` 的 `PIO_VERSION` 或 ini 的版本，跑 `npm run fw:build`，此行一起改。每個 env 都連結得過；`.github/workflows/firmware.yml` 在動到韌體的 push 進 main 時全部重編，RAM 溢出就在那裡失敗。最緊的是 `drg_st10_trace*`（餘 8560 B）與 `drg_st10_prof*`（餘 7500 B），共 131072 B（該 workflow 2026-12-22 在 `90de93feb` 的輸出）。

**已驗證（主機端，逐位元）**：核心與 Python 韌體（E4 前的規格，12-01 退役）在同一組真實 `Drive`／`Bus` 模型上鎖步共模擬，逐步比對驅動器收到的命令、匯流排上的幀、內部狀態（`-ffp-contract=off`，連加法結合順序都照抄）；退役時各情境錄成每平台 golden（`tests/test_g474c_scenarios.py`、`tests/test_g474c_app.py`），改了送出內容要以 `--force-regen` 重錄並審查；線上格式與 `hwc/motor/wire.py` 的編解碼器逐位元組互比；`fw_bittime`、`fw_canbits` 對獨立的第二實作。**未驗證（無法在主機端驗證）＝下列 bench 項**；每項寫了怎麼驗。

**bench 清單**（依序做；上電前先做 §7）：

| # | 項目 | 怎麼驗 / 過關 |
|---|---|---|
| 1 | 板子假設（`board.h`：HSE、腳位與 AF、USB VID/PID、LED、console、IWDG 時間） | 對著實際板子的原理圖逐行改；`pio run` 後 console 開機行印出板名、`fw`、時鐘 |
| 2 | **雙精度成本**：G474 的 FPU 只有單精度，核心用 double ＝ 軟體浮點 | 在 `hal_tick_event` 前後讀 DWT->CYCCNT，記最大值（800 Hz 週期 1.25 ms ＝ 212 k 週期；ISR 佔用過 ~50% 就要改）。太貴的處置是個設計題（改 float 就不再逐位元等於 Python 模型：重做比對門檻），不是開機問題。**實測（2026-11-25，ON、6 顆、`LOG!` 的 `cpu:` ＝ SysTick 1 kHz 取樣在 ISR 內的比例）：2 條 × 3 顆的 F5／讀取排程 ≈ 3100 事件/s、每個 ~150 µs，中斷內 ~90%，主迴圈被餓過 ≥400 ms（約每 60–100 次 Enable/Release 一次，當時狗其實是 400 ms，見第 15 項）；砍掉逐位元 CAN 幀長（查表）、double 比較（`firmware/g474/src/hal_dcmp.c` 以整數位元比，`-Wl,--wrap`）、每個 slot 的除法與 ceil（tick 索引快取）、TX 完成事件的重排程、時間換算的 64 位元轉換後約 65–68%。`drg_st10_prof`＝正式碼加 PC 直方圖（`PRF!`，caller 由堆疊回溯）可重量。剩下是 double 加／乘／除（~25%）與 USB／STATUS（~12%）：再降要動資料型別（見上）** |
| 3 | 170 MHz 時鐘、HSE 起振、PLL 鎖定、TIM2 實際頻率 | MCO 腳量；或主機 `host/clock` 的偏差斜率（應 < 50 ppm） |
| 4 | **FDCAN ↔ 42D 互通**（取樣點 79–80%）、六顆同時的 ACK 容差 | 單顆 → 兩顆 → 全部；用自動回報週期量每顆時脈偏差（1 s）；`S` 行的協定錯誤、仲裁失敗保持 0 |
| 5 | **時間戳準確度**：TIM3 外部時間戳與 TIM2 的偏移、`fw_can_bits` 的幀結束 | 邏輯分析儀接 CANH：對比 SOF 與 `X`／讀取回覆的時刻（偏移應在 1 tick ＝ 0.1 µs 內，其餘是殘差）；幀長對示波器實測 |
| 6 | **F5 送出抖動**（單一優先級下 USB／FDCAN ISR 的互相延遲） | 分析儀量每顆 F5 的 SOF 相對該顆 tick 預測；對 g474-delivery 的送達抖動預算與 mechanics E8 的六顆實際偏斜；USB 滿載下重量 |
| 7 | USB CDC 吞吐：800 Hz TARGET（約 36 B）＋ STATUS（約 130 B）≈ 130 kB/s | 主機 `seq` 不應有缺口；`usb_lost` 計數 0；拔插、休眠、主機程式重開後自動恢復 |
| 8 | 主機靜默 250 ms → 保持在量到的位置（host_quiet），沒有計時 release；USB 拔除 | 故意停送 TARGET：250 ms 後 STATUS 仍 on 且各腿保持、HEALTH quiet 旗標；送回的 TARGET 被拒、保持不變，MOTION 才結束（SC3）；MOTION 後第一個遠離保持姿態的 TARGET 仍被拒；靜默 30 s 仍 on、無 F3 0（`tests/test_g474c_admit.py`、`firmware/g474/test/ut_silent.c`） |
| 9 | **非冷開機重啟** | 故意讓 ISR 卡住（除錯用）→ IWDG 50 ms 重啟 → 開機直接 fault；驅動器 0x98 在 300 ms 內自停；Release→Enable 恢復。HardFault 同理 |
| 10 | bus-off 恢復、卡幀取消、3 次／10 s fault | 拔一顆的 CANH 或短接 CANH-CANL：看 `A`／`X`／`E` 行，恢復後 50 ms 靜默，第 3 次進 fault。**G474 FDCAN 清 INIT 後的實際恢復時間**未知 |
| 11 | 0x9D 跳脫 → 清除（0x3D）流程 | 堵轉一顆：其餘保持、Clear 後 1.4 s 自動致能、重同步。以 `S`／STATUS 看 |
| 12 | 開機找原點（`0x35` mod 16384 ＋ CONFIG 圈數） | 逐腿手轉到已知曲柄角，開機後比對 STATUS 的 q 與 FK 的 home。**CONFIG 圈數這條路徑只驗了語意**（Python 模型沒有圈數，不是逐位元比對） |
| 13 | 腿↔位址、符號、圈數（`host/cal/calib.py`） | 用 `host/cal/calib.py` 流程，逐腿小動，確認 q 的正方向與 CAD |
| 14 | 讀取 100 Hz ＋ F5 的匯流排負載 | 分析儀量匯流排忙碌度，對 §3 的預算 |
| 15 | 看門狗與主迴圈 | `LOG!` 的 `iwdg pr=3 rlr=50`（HAL 寫的預除頻曾沒生效、讀回 6＝/256＝400 ms 的狗：`watchdog_init` 現在讀回驗證）；環境 `drg_st10_prof` 的演練字：`HNG<n>!` 讓 ISR 忙 n×10 ms（40 ms 活、60 ms 重啟）、`STV<n>!` 讓主迴圈被擠 n×100 ms（400 ms 活、500 ms 重啟）、`MPO!` 不告訴核心就打開馬達電源開關 PE4（等於外部切 24 V：核心照常往沒人 ACK 的匯流排送，#632）；環境 `drg_st10_prof_ungated`＝同一映像加 `-DHAL_ERRCB_UNGATED=1`（協定錯誤回呼回到 12-12 事件時的樣子：每次一行主控台加 snprintf，無 100 ms 閘），與 `drg_st10_prof` 只差這一處，是 #632 的 A／B 對照（`tests/test_g474_drills.py` 守住這些字只在測試環境）；除錯暫停時 `__HAL_DBGMCU_FREEZE_IWDG` 有效 |
| 16 | CAN 幀長（HAL 的 `DataLength` 是原始 DLC 碼 0–8，`hal_can.c` 有 `_Static_assert`；主機端只驗過語法） | 分析儀量一顆 8 位元組的 F5 與一顆 2 位元組的 `0x3A`；回覆全被核心收下（`bad_crc` 為 0，`stray` 為 0） |
| 17 | TX FIFO 深度 3 vs 控制幀突發（Enable 每條 bus 6 幀） | 分析儀看 F3 1→（50 ms）→0x92→F5 的順序；`S` 行 `tx_failed` 非零時，控制幀仍全數送出（核心佇列），F5 少一個 tick 無妨 |
| 18 | bus-off 時 FIFO 裡的控制幀 | 短接 CANH-CANL 時下 Stop：恢復後 F7 送出、STATUS 的 `stop: F7 not yet on the wire` 消失；FIFO 裡的 0x92 遺失 ⇒ fault |
| 19 | 接管與 reboot（§6「接管之後」） | 故意讓 G474 在 on 時重啟：開機 fault、各腿 F7 停在原處（不跳、不送 F5）、Stop 煞停、Release、逐腿 reboot（平台坐在降落位）、`qok` 全滿後 Enable |
| 20 | **開機迴圈自救**（`firmware/g474/core/fw_bootloop.c`；`main` 一開始：`firmware/g474/src/usb_link.c` `dfu_if_asked(cause)`） | 連續 `FW_BOOTLOOP_N`（5）次由看門狗（IWDG）重開、其間主迴圈沒有跑滿 `FW_BOOTLOOP_OK_S`（3 s）→ 晶片自己進 ROM 的 USB DFU（AN2606 跳轉，與 `DFU!` 同一條路），主機再燒好映像，不需人碰板子（J3 退為最後手段）。計數放 TAMP `BKP0R`（高位元組標籤 0xB1＋計數；與 `DFU!` 魔術字互斥）；只算看門狗重置（HardFault 結尾 `hal_halt()`、停擺、時鐘或 CAN 初始化被拒都收在它），電源／NRST／要求的軟體重置歸零；跑滿 3 s 歸零。演練：環境 `drg_st10_bootdrill`（USB 起來前每次開機都 fault，**自帶逃生**：`firmware/g474/core/fw_bootdrill.h`，BKP31R 用原始 RCC->CSR 旗標數連續看門狗開機，超過 `FW_BOOTDRILL_MAX`（8）次就不再 fault、正常開機，所以 breaker 失效也不會把板子留在只有 J3 能解的迴圈裡；它不涵蓋的：備份暫存器不跨看門狗重置保留、看門狗重置不設旗標，兩者都是硬體保證）＋`sh firmware/g474/bootdrill.sh <drill.bin> <good.bin>`（驗收並印出走哪條路：DFU 裝置在演練映像啟動後 ~3 s 內先出現＝PASS（breaker）；序列埠先回來＝FAIL（fallback，自動刷回好映像、退出碼 1）；再燒好映像後序列埠回來；`flash.sh` 找不到序列埠也不在 DFU 時最多等 30 s 讓開機迴圈走到 DFU）。**實機演練（2026-12-13，兩次）**：板子無人在場自行進 DFU 並恢復，但 DFU 在 leave 後 35.5–35.6 s 才出現而非 ~3.5 s：ROM 的 DFU 把 IWDG 留在 /256（一隻 32.8 s 的狗），第一次 fault 要等它，32.8＋4×0.5 s（#892）；`firmware/g474/src/hal_halt.c` `hal_dog_arm` 自己寫入 512 ms 週期：第一版（PR 與 RLR 連寫、在啟動鍵之前）重跑仍是 35.95 s（ROM 留下的狗保持 /256），第二版改成 `watchdog_init` 已證實有效的順序（先 0xCCCC 啟動、0x5555 解鎖、PR 單獨寫並等 PVU、RLR 單獨寫並等 RVU、0xAAAA、讀回到位才停）預期回到 ~3.5 s（待驗證）。**修後的實機驗證待排進實機窗口**（核心邏輯 `ut_bootloop.c`、膠水 `tests/test_g474_bootloop.py` 已測）。**初始化期的狗（#834）**：`main` 在 `dfu_if_asked` 之後立刻啟動 8.2 s 的 IWDG（`firmware/g474/src/hal_halt.c` `hal_dog_boot`，/64；ROM 的 DFU 不能在已啟動的 IWDG 下跑，所以不能更早），`watchdog_init` 再接手成 50 ms；因此 `watchdog_init` 之前的**卡住**（不是 fault）也變成一次被計數的重置，五次進 DFU。8.2 s 是推導不是量測（健康的初始化是數十毫秒、HAL 最長等待是 5 s 的時鐘切換逾時）；實機驗證用 `drg_st10_bootdrill_hang`（`HAL_BOOT_DRILL=2`：用 `for(;;)` 取代 fault）＋`DFU_S=120 sh firmware/g474/bootdrill.sh`，預期 DFU 在 5×8.2 s≈42 s 出現。「`dfu_if_asked` 之前的 fault」（#834 第 2 點）不改：只能在 `hal_mpwr_init` 之前計數，會放棄「馬達閘極最先」的順序。 |

**CANable2（雲台）的第一次接觸與恢復**：BOOT 鍵插上 USB 進 DFU，先 `sh firmware/g474/flash.sh --read-only <dir>`（舊韌體與 option bytes 備份，不完整即失敗），再 `SP2_BUILD_MACHINE=gimbal sh firmware/g474/flash.sh <firmware.bin>`。PB8 同時是 BOOT0 與 CAN RX：不改 option bytes（BOOT 鍵是唯一的硬體恢復路徑）；USB 60 秒沒有主機就自行進 DFU，真正上電（`RCC_CSR_BORRSTF`）後不啟用。**尚未在板上量過**：匯流排與驅動器電源接著時，冷啟動 10 次與軟體重置 10 次必須全部起在韌體；只有出現進 DFU 才另行設計。

**線上行為契約**（格式正本是 [`hwc/motor/wire.py`](../../hwc/motor/wire.py)，韌體與它逐位元組互比；USART2 另有文字 console：`A`／`X`／`S`／`E` 行）：
- CONFIG（腿↔位址、方向、圈數）沒收到前不開機：核心不輪詢、不致能；開機原點用 CONFIG 的圈數。**只在 booting 或 off 接受（REPLY ok=1），其他狀態一律 ok=0**（含相同的內容）：通電時絕不重新對應。booting 中收到不同內容就重頭開機。
- STATUS 固定 800 Hz（F5 timer 的每一 tick），任何狀態都一樣（USB 忙時丟 STATUS，不丟 REPLY）。
- PC 靜默 250 ms（on 時）→ host_quiet（保持在量到的位置，不 fault，也不 release，#945、#953；見上，PC 的幀斷了）；**所有 fault 都保持致能**（`fw_fail` 唯一擁有者：凍結在量到的位置，不放開；#953），出路是 `enable`（fault 的 Enable＝確認原因已除，從保持的姿態直接恢復 on，驅動器全程不放開；**follow fault（#341）例外：從 follow fault 做的 Enable，或 Stop 之後（fault 已落到 stopped）做的 Enable（follow_mask 保留到那條腿被歸零或 Release 為止），走這條路；fault 之後又疊了別的 fault、Clear、fault 發生時 E-stop 已在（煞停中）則維持舊的原地恢復：停止跟隨的那一條腿先 F3 0 → F3 1（清掉它累積的落後）→ 0x92 → F5 現位，其餘腿全程保持，之後才 on（`fw_power.c fw_reenable_legs`；F3 沒被接受就 fault 並點名該腿）。該腿從 F3 0 到 F3 1 沒有力矩，至少 `FW_SETTLE`（50 ms；0x3A 讀值晚到會更久），F3 1 每重問一次再加 50 ms，這段時間其餘 5 腿保持，平台可沿它唯一的自由度下沉一點（Release 讓六腿全放，在任何姿態都安全）；F3 1 之後、0x92 之前該腿 `unzeroed`：不送它任何絕對 F5（它的座標被 F3 1 平移了清掉的落後），這段時間若來了 Stop 或另一個 fault，之後的 Enable 一律拒絕（`re-enabled but not zeroed`），要先 Release；F3 0 不會解除 `unzeroed`（拒絕 F3 0 的驅動器座標仍是平移的），只有 0x92（或馬達電源斷）會；歸零前要有新讀值且該腿靜止，否則 0.5 s 後 fault**；腿被 trip、無 qok、無原點、讀值過期或驅動器已失致能時照拒，那些走 clear／reboot／release；原因仍在就自己再 fault），`release` 只是明確的選項（`next` 把 enable 排在 release 前）；其他 fault（接管腿不收 F5，靠自己的參考保持）**絕不自動 enable**；主機的 stop（F7 煞停並保持）在 on／enabling／fault／clearing 與「booting 且有驅動器被接管」收，在 off／booting／stopped 拒絕（沒有在動的東西）。stopped 與 clearing 沒有 F5 心跳：那幾顆靠自己的 0x98 硬停並保持致能。
- **fault 中的 stop 不一定留在 fault（#276）**：trip 以外的 fault（靜默、腿不回答、boot 已完成的其他原因）收到 stop，所有 F7 送出後**轉為 stopped**、清掉 fault（`fw_power.c` `fw_stop_settle`）；F7 還在佇列裡（匯流排忙）時維持 fault，STATUS 文字寫 `stop: F7 not yet on the wire`。trip 與 boot 未完成的 fault 仍留在 fault（trip 要 Clear；boot 未完成要 reboot）。這讓主機重連後的 stop 必定落成 stopped，不留下不可清除的 fault（`ut_silent.c` `a_stop_after_a_host_silence_settles_to_stopped`）。
- CRC-16/CCITT-FALSE（poly 0x1021、init 0xFFFF、check 0x29B1）：C 與 Python 各驗 `"123456789"`。COBS 用標準形（254 個非零位元組 ＝ 0xFF ＋ 那 254 個，後面不跟 0x01）；解碼兩種都收。
- STATUS 固定尾巴 `<6q6f6BHHB` 之後是文字：`tgt`（**收下的** TARGET 幀數，mod 65536：ON 中是進了軌跡的；不在 ON 的狀態忽略主機但仍算（主機的聾子檢查每個狀態都跑）；晚到／重播／NaN／出包絡／qok 不全的不算，各有計數 `usb_late`／`usb_rejected`，console 每 256 筆一行 `E TARGET …`）、`ack`（最後處理的 POWER/CONFIG 的 seq，被拒也算）、`qok`（腿的 q 是不是曲柄角；不是的腿 q、t 報 NaN）。
- **TARGET 的入場**（`fw_admit.c`）：順序（tag 必須大於上一個，晚到或重播的丟掉、**不餵靜默計時**）、有限（NaN／Inf 是 fault）、在包絡內（每條曲柄的認證範圍 `FW_Q_*`＝web/assets/motion_space.json 的 `crank`，奇數腿鏡像；出界是 fault，保持目標）、限速（超過主機自己認證的馬達轉速 `FW_SLEW` 的步被削到它並計 `usb_slewed`，不是 fault；Enable 後第一幀從平台現在的姿勢走過去）；播放外插（最多 25 ms）的結果也夾在包絡內；F5 的 24 位元欄位送不下的值是 fault，不送截斷值；兩個播放幀間距小於 `FW_PLAY_DT` 時斜率以下限計。
- 金標準幀 `tests/fixtures/wire_frames.json` 是唯一來源：`firmware/g474/test/vectors.h` 由它產生（`sh tools/regen.sh` 寫出並在 lint 比對），C 單元測試與 pytest 都對它跑。

**`fw_log` 與線格式**：`fw_log` 的 64 位元十進位自己寫（newlib-nano 無 `%lld`）；`wire.py` 檔頭說 CONFIG 的 crc32 取 18 位元組，實際是 `seq` 之後的 24 位元組（`<6B6b6h`），主機（Python `wire.py`）與 C 兩端都用 24。

移植來源：ESP32 ESP32 CAN 橋接韌體（已移除）的未回請求計數（`expectReply`／150 ms 放棄／3 ms 靜默）、告警格式。

## 10. 現行韌體的定案（非顯然行為）

- **讀值節拍**：`FW_FLAG_EVERY=5`（`firmware/g474/core/fw_cfg.h` 預設：`fw_slots.c`／`fw_reads.c`）。共模擬量測：中位 10.04 ms、p99 14.21 ms、98.5 Hz。
- **鎖定窗** `LOCK_ERR` = 50 µs（韌體 `FW_LOCK_ERR`）；未鎖定 tick 只多花 CPU，不影響安全。
- **follow_check 視窗**：從 F5 行程超過 `FW_FOLLOW_SPAN` 那刻起算，再等 `FW_FOLLOW_WIN` = 0.3 s 才故障；靜止的驅動器遇一步大跳不會誤判。
- **讀值年齡**：host `AGE_MAX` = 0.1 s = C `FW_READ_FRESH`；`READ_HZ` = 100.0（`host/machine/machine.py` = C `read_hz`）。C 專屬的 `FW_READ_MAX` = 0.030 s（排程上限）在主機端沒有對應常數，是預期的。
- **韌體只有一份實作**：退役的 Python 韌體模型已刪，C core 是唯一實作（beat、讀值年齡上限與 FIFO 重問、follow_check 視窗都在其中），驗證靠 `--machine emu`（跑同一份 C）與 `firmware/g474/test/ut_*.c`。
- **FW_ID**＝crc32（`firmware/g474/fwid.py`，唯一計算處）：源碼去註解、空白正規化、字面值原樣，再加建置旗標（不同 env 的 ID 不同）；註解與排版不改 ID，程式或旗標才改。
  主機不自算期望值，只比對校準的 `meta.fw`（不釘則只記錄），故 production 重編不會被拒、註解改動不需重燒重標。
- **生命週期模糊測試** `firmware/g474/test/ut_fuzz.c`（純 C，150 種子 × 4 s 虛擬時間，隨機電源指令、驅動器 mute／frozen／trip、bus-off、USB 靜默）：每 tick 檢查「braked 的狀態不送 F5」與「ON 的腿有有限目標」，是現行回歸測試。
- **HEALTH 幀 `0x83`**：10 Hz（每 80 個 STATUS，`FW_HEALTH_TICKS`），序號自己一套；承載 `f5_deferred／f5_clipped／stray／bad_crc／tx_refused`（各 u32，開機累計，低 32 位），以及每腿 `asks／misses／skips／slips／giveups`（`misses` 是連續計數，收到回覆歸零；`giveups` 才是累計）。尾端另有：`reset`（u8，`wire.RESETS`：power／pin／software／watchdog／lowpower，開機時鎖存；power 是上電或欠壓，STM32 同一旗標分不開）、`up_ms`（u32，開機後毫秒）、各腿整圈數 `turns`（6×i16）與 `turns_crc`（u32，以這組圈數算的 CONFIG CRC；與 STATUS 的 CRC 相同即沒有不同）。再尾端（wire rev 3，在馬達電源之後）是整圈模糊的結構化欄位：`amb`（u8，bit i = 第 i 腿的上一次原點被判模糊拒絕、之後未被接受）與 6×i16 Δ（十分之一度，與故障文字印的數字相同）。主機以它判定哪幾腿模糊（`host/served/realturn.py` `named_legs`），**不讀故障文字**（192 位元組，三腿同時模糊時放不下）。放在 HEALTH 而非 STATUS：STATUS 以精確長度解碼，加尾會讓舊主機丟掉每一幀；STATUS 的旗標位元也已用盡。舊版長度仍可解（缺的欄位為 `None`，不是零）。
- **FDIAG 幀 `0x88`（#1866）**：一次跟隨故障的診斷，讀完（或被上限、第二個故障、電源指令、斷電打斷）後隨下一個 HEALTH 送出，埠拒收就下次再送；故障（或 Stop）仍在時約每秒重送同一筆，主機以 `(n, t)` 去重。內容：開機以來第幾次 `n`（CONFIG 讓核心重新初始化時連同還沒送出的那筆一起保留）、腿、怎麼結束、結束時有沒有對該腿下保持令、故障與結束時刻、當時的命令角與讀角，以及六個暫存器各自的詢問時刻、回覆時刻（沒有＝沒問／沒答）與驅動器送來的原始位元組（格式見 `hwc/motor/wire.py`）。主機在 link log 記一列 `follow_diag`（`hwc/motor/linkwatch.py` `diag_row`），每個暫存器標 `answered`／`timed_out`／`never_sent`／`cut_short`。**方向**：命令角、讀角與 `0x35` 是曲柄角；`0x39` 與 `0x32` 是驅動器自己的方向（這一列的單位寫 `drive direction`，fault 文字裡的 `0x39 error` 與 `0x32` 也是），鏡像腿（CONFIG 的 `sign` 為 −1）上與曲柄相反。**`held` 是下令，不是上線**：診斷結束那刻（`done_ms`）韌體交出該腿的保持 F5，匯流排在 bus-off 恢復中就更晚才送出，故障先被離開則不送（#1866 審查的 5000 個隨機情境：3136 筆 held 中 69 筆晚於 2 ms、最晚 53 ms，4 筆沒送）；fault 文字的 `held after` 相同。fault 文字（192 位元組）只是摘要，會截斷。相容：舊韌體不送、主機就沒有這列；舊主機每收到一幀記一次 `bad`，其他幀不受影響。
- **主機端**：`host/tapes/runlog.py` `RunLog.health`（`Health`，必填；模擬機與缺 `h_tec0` 的舊檔 `present=False`）；`tec0／tec1／rec0／rec1` 是當下值不是累計；`Recorder.attach(host, machine)` 需傳 machine，`Machine.has_firmware` 區分有無 G474。整圈數連續性由 `host/safety/continuity.py` 記錄並以 ORIGIN 採用；故障現場由 `hwc/motor/linkwatch.py` 留存（`health` 計數變動或每 60 s、`g474_boot`、`follow_diag`；其間每一幀 HEALTH 都在原始紀錄裡）。

**驗收**：`jobdesk fw-test`（C 單元測試）、`jobdesk test tests/test_g474c_*.py`（金標準幀 `tests/fixtures/wire_frames.json`；pytest 只在 jobdesk 任務內跑，CLAUDE.md 規則 3）。
- **馬達電源開關（使用者 2026-12-11）**：PE4 → MOSFET 閘，切 24 V 到驅動器；板上有 10 kΩ 閘源下拉＋約 100 Ω 串聯閘電阻，所以從上電到韌體說 ON 之前閘一定是低（電源關）。極性常數 `board.h` `BOARD_MPWR_ON_LEVEL`＝1（N 通道、閘高＝通電；實機證實，見〈SERVO42D 的上電時序〉：驅動器在這個開關 ON 之後才有回應）。規則全在 C 核心（`firmware/g474/core/fw_mpwr.c`，模擬器跑同一份）：開機為 OFF；OFF 任何狀態都收；ON 只在目前為 OFF 且過了 off-dwell（`FW_MPWR_DWELL_S`＝3 s，**假設**：大電容放電與驅動器重啟）才收，否則 REPLY 拒絕並說明；OFF 時六顆驅動器視為斷電（讀值無回、不再算 enabled）；ON 之後的整段開機由韌體自己做完（§6〈開關上電後的開機〉），主機不送任何復原指令。線上（`hwc/motor/wire.py`，純加法）：下行 `MPWR`（seq、level：0 關／1 開／`MPWR_QUERY` 只問）→ 上行 `MPWRST`；HEALTH 多一個能力尾段，舊韌體沒有（`HealthMsg.mpwr = None`），`DFU!` 路徑位元不變。 HEALTH 再接一段下行丟棄計數（`HealthMsg.down`：bad COBS／bad CRC／overrun／其他，依原因計，`fw_wire.c` `fw_deframer`，#519；接在馬達尾段之後，舊韌體沒有＝`None`；只計數、不重送）。主機動詞 `power motor on|off|ask`（`host/machine/motorsupply.py`），frames 帶 `motor_supply`；主機等待迴圈與板子狀態（`host/safety/boardstate.py`）據此區分「沒供電」與「驅動器故障」。


### IMU 串流速率對 G474 的成本（2026-12-12 REAL，六腿 Enable 持住、板靜止，各 60 s；原始資料與一頁表 `bench/results/2026-12-12-imu-rate-ab/`）
關閉／200／500／1000 Hz 的 `tx_refused`/s：144／141／245／598；`f5_deferred`/s：132／127／167／173；六腿 skips/s 約 31／34／38／65；giveups 與 misses 皆 0、無 fault。ESP 1000 Hz 心跳（約 50 B，G474 逐位元組解析、不產生 AUXLINE、不走 USB）`tx_refused` 391：比關閉多出的成本五成以上在逐位元組解析。**200 Hz 與關閉無差；500、1000 Hz 有。`IMU_RATE_MAX` 維持 200。** 關閉時的基準 `tx_refused` ~140/s，高於 12-01（5.6）與 12-04（17–33）的紀錄，原因未查。**ESP 端平均**（`imu avg 5`，輸出仍 200 Hz，ESP 內部 1 kHz 讀取）：靜止板 40 s、gyro 濾波 41 Hz，50–100 Hz 頻段密度 gyro 4.5→3.2 mdps/√Hz、accel 152→108 µg/√Hz；0.5–5 Hz 幾乎沒變（gyro 7.4→7.1）；再加 accel 濾波 92 Hz（`adlpf` 2）50–100 Hz accel 降到 64。skipped／drop_imu 為 0。OTA 回滾：開機即當機的映像自動退回原映像（reset=4，不需人）。
