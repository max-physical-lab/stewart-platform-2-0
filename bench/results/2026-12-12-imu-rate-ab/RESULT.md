# IMU 串流速率 A/B（2026-12-12，REAL，六腿 Enable 持住、板靜止）

每格一個 60 秒窗（前 5 秒穩定期不計），HEALTH 計數的每秒增量；`ab.py` 產生（`git show 48d638897:bench/results/2026-12-12-imu-rate-ab/ab.py`），原始列在 run*.jsonl，tape 在 felix `~/sp2-state/tapes/imuab-*`。
hub 為 02d9be156（G474 韌體版本當時沒有記錄）；hub 把 `IMU_RATE_MAX` 暫時提到 1000（只在 felix 部署樹，已還原為 200）。felix load average 3.5–4.6（同時有別的 session 的 CPU 工作），量測期間 6 條腿 giveups = 0、misses = 0、無 fault。

| 條件 | tx_refused/s | f5_deferred/s | skips/s（六腿和） | slips/s（六腿和） |
|---|---|---|---|---|
| off | 144 | 132 | 30.6 | 4.8 |
| imu200 | 141 | 127 | 33.9 | 4.4 |
| imu500 | 245 | 167 | 37.7 | 8.5 |
| off | 134 | 129 | 31.5 | 4.8 |
| imu1000 | 598 | 173 | 65.0 | 12.5 |
| hb1000p25 | 391 | 167 | 51.1 | 10.5 |
| off | 147 | 131 | 30.7 | 5.4 |

`hb1000p25`：ESP 以 1000 Hz 送約 50 B 心跳行，G474 逐位元組解析但不產生 AUXLINE、不走 USB，用來拆成本。

## 結論（只寫量到的）
- 串流 200 Hz ≈ 關閉（tx_refused 141 vs 144 / 134 / 147；兩次關閉之間相差 ±7%）。
- 500 Hz：tx_refused ×1.7、f5_deferred ×1.3、slips ×1.8，已超出關閉的重複誤差。1000 Hz：tx_refused ×4.1、skips ×2.1、slips ×2.3。六腿皆無 giveups、無 fault，驅動器沒變聾（12-04 曾有一次）。
- 成本拆解：`hb1000p25` 只做位元組解析就已到 tx_refused 391（關閉 145 的 2.7 倍），其餘 598 − 391 ≈ 207 才是每行的 AUXLINE／USB。也就是 1 kHz 的代價有五成以上在 G474 逐位元組解析，與是否上傳無關。
- 計劃的閘門（500 或 1000 在統計上等同關閉才跳到 2A）**不成立**：`IMU_RATE_MAX` 維持 200，不做 2A。
- 關閉時的基準本身是 tx_refused ~140/s，遠高於 12-01 的 5.6/s 與 12-04 的 17–33/s（文件 §controller-g474）。原因沒有查（建置不同、felix 負載、或統計定義變過都有可能），這代表舊 A/B 的絕對數字不能直接和今天比，只能比同日同條件的相對值。
- 未量：G474 `LOG!` P 統計（要關 realsession 用 pyserial 讀）、ESP `counts` 的 skipped/drop_imu（串流中答覆被擠掉，只有 off 窗取得：skipped=0 drop_imu=0）。
