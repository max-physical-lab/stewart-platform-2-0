# 單馬達實驗室：目前能力與限制

入口是 `uv run python -m bench.jog`，預設 `127.0.0.1:8740`；`/fan` 和 `/imu` 同服務。可用 `--port` 指定 bridge、`--ratio` 指定減速比。開啟服務會掃描驅動器；本機沒有獨立的實體安全聯鎖，操作前依現場規程確認設備。

軌跡以輸出軸角度計算並保存。畫面可切換顯示及輸入為馬達軸或輸出軸，減速比在啟動服務時固定，並記錄於每次實驗。正弦、線性掃頻與步階的起訖可設平滑時間；平滑曲線使用與 `host/scripts.py` 同形的 cubic smoothstep。F5 目標由 G474 bridge 的 TIM2 比較中斷依固定時間格送出（`firmware/g474/bridge/stream.c`）：主機把絕對目標預先填入板上 ring（約 150 ms 前瞻），送出時刻不經 USB 與主機排程。主機落後超過 100 ms 時板子自行送 F7 並停止。

每次實驗存在 `design/out/bench-lab/<id>/`，包括 `manifest.json`、`events.jsonl.gz` 與 `raw/experiment.json.gz`。raw 保留 `bench.metrics.load` 所需欄位；events 記錄主機提交、bridge 原始文字及取樣。記錄失敗或佇列溢出會中止實驗並標為 incomplete。歷史頁可下載設定、原始檔、事件與速度分析；比較圖以各次開始時刻及中心位置對齊，跨次比較不代表兩筆資料共享時鐘。

速度分析以同一驅動器、相鄰兩個 `0x31` 位置所夾住的 `0x32` 回覆作對照，並提供位置解析度所造成的速度量化幅度；不推論重複讀數的原因。位置差分使用實際 bridge 時間間隔；取樣間隔異常時切斷速度／加速度估算。圖上的理論與回報依主機時間近似對齊，不能用來宣稱精確相位或線上延遲。

## 尚未證實及已知限制

- 單顆馬達的實測（2026-11-14，ID 3、零負載）：板上入列時刻對理想時間格的遲延 σ ≈ 0.2 µs（最大約 20 µs）；FDCAN 起始幀時戳（2 µs 解析度）量到的線上間隔，無讀取時 σ ≈ 0.7 µs（20 Hz–3 kHz 皆是），同時讀位置／速度（約 80 幀/s）時 σ ≈ 10–25 µs，原因是回覆幀佔用匯流排（單次最多延後約 0.25 ms）。這是 F5 在 bus 1 上的 TX 事件，不是驅動器實際處理時刻。
- 與驅動器同 ID 的回覆幀偶爾與 F5 同時起跑而碰撞（約每 20–40 s 一次，與讀取同時才有）。串流期間 bridge 關閉 FDCAN 自動重送（`can_retransmit(false)`，`S` 行第 4 欄=1），碰撞只掉一個 F5（線上間隔出現一個 ≈2 個週期的洞，TEC 峰值 7）；原本開著重送時是 17 次連續失敗、1.4 ms 卡頓、TEC 134（接近 error-passive）。串流結束後自動恢復重送。
- ≥ 約 950 Hz 的 F5 讓驅動器（每約 1 ms 服務一個同 ID 幀）沒有餘裕回讀取，位置回授逾時而中止；實驗頻率建議 ≤ 800 Hz。
- 現有 bridge 一次等一個回覆；無回覆時等待 150 ms 後才處理其他佇列，停止命令也可能受阻。主機只保留有限的待送目標，但不能保證實際停止優先或停止延遲。
- 串流期間主機失聯 100 ms，板子送 F7 並停止（已實作，未做實機失聯測試）；非串流命令仍無看門狗。停止按鈕只代表送出停止命令，不代表確認停止。串流中 bridge 的卡住幀偵測（`can_watch`）改由中斷內的 FIFO 滿載計數負責。
- `0x31`／`0x32` 回覆沒有請求序號，讀取逾時後的遲到回覆無法可靠地與新請求區分。本實驗遇逾時即中止並要求重新連線；重新連線也不構成任意長遲到回覆不會出現的證明。
- UI 的 878 Hz 是舊單馬達通訊預算推算，並非本 bridge 或目前裝置的驗證範圍。正式 2.0 的約 800 Hz 命令與每腿 100 讀取時槽／秒只作對照；此實驗室尚未實作或驗證等價的 G474 排程。F5 使用協議欄位最大值 3000 RPM，沒有額外軟體速度上限；不表示驅動器一定可達該速度。
- 沒有實機量測的發送成功率、停止延遲、失聯行為、曲線精度或新的頻率驗證範圍。舊的歷史靜止資料不能診斷運動時 `0x32` 重複的原因。

在確認可追溯的 CAN 線上時間、停止優先、失聯處理及單馬達排程前，這是開發中的實驗室，不是完整驗收的正式控制系統。

## 2026-11-14 tuning pass (motor ID 4, no load, 16:1)
- **Periodic 2 s glitch, fixed in firmware:** with no IMU fitted, `imu_poll` re-probed every 2 s and blocked the main loop 10–25 ms; one position reply was stamped late (12–15° error at 1600 RPM, err_max 15° → ≤1.4°). The IMU is now skipped while a stream or `P` poll runs.
- **Read rate 250 / 400 / 500 Hz (F5 500 Hz, 100°, ω6, glitch-free):** error rms 0.167 / 0.175 / 0.158°, wire σ 87 / 87 / 50 µs: no meaningful difference. 100–600 Hz all within 0.15–0.17° (fast) and 0.043–0.049° (slow). F5 250/333 Hz are worse than 500; 700 is no better.
- **Lead × acceleration feed-forward (lead 2.5/3.5/4.5 ms × ff 0–100 ms²; 100° ω6 and 150° ω5):** lead 3.5 ms, ff 0 is best (0.15° / 0.19° rms). Any ff makes it worse (0.27–0.31° at 100 ms²); lead ±1 ms costs 2–3×. Gain is 1.000 and the residual has no dominant frequency, so what remains is broadband (dead band, quantisation), not delay or lag. `ff_ms2` stays available (default 0).
- **Speed/acceleration plots:** their spikes are measurement noise (reply stamps snap to the drive's ~1 ms tick; slow-speed ripple is 86–89 % above 100 Hz), not motion.
- **One unexplained dropout** (TEC 128, drive reported disabled at ~2.7 s of a 150° sweep; identical rerun fine); power-cycle recovers.
