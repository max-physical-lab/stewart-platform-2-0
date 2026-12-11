# 滑齒管線：IMU 哨兵 → 稀疏腿求解 → 相機

腿的輸出齒滑掉（讀數 = 真值 − δ，δ 為曲柄角度）。設計順序（使用者 2026-12-11）：① IMU 常駐，回答「有沒有滑」；② 未知 1／2／3 腿，一個演算法偵測並修正；③ 解不開就交給相機（`calrun.vision.*`，獨立模組，不變）。

## 零件（每個動詞一個主人）

| 層 | 檔案 | 做什麼 |
|---|---|---|
| 偵測 | `host/calrun/slipwatch.py` | 伴隨執行緒，每 30 s 在靜止時取 1 s 重力，與讀數 FK 預測的板傾角比。連續 K=3 次超過 `CLEAN_DEG` 才報「滑」。只偵測，不寫、不鎖 Enable。動詞 `calrun.slip.watch` |
| 求解 | `host/calrun/slipsolve.py`（純函式） | 假說＝腿子集（≤3）＋曲柄偏移。逐腿數網格搜尋（`host/calrun/imusearch.py` 的核）再最小平方細化；分數＝n·misfit²/σ² ＋ `PENALTY`×腿數；活著的假說＝分數在最佳者 `LIKELY` 以內。只剩一個且 ≥2 姿態才是 `slip`。`plan_probe` 選能最大分開倖存者的相對動作 |
| 流程 | `host/calrun/slipflow.py` | `zero.apply` 的來源 `slip`：取讀數→解→模糊就探測（六腿相對 `Nudge`，±`PROBE_DEG`，真姿態須留在 `TASK_BOX`）→最多 `ROUNDS` 輪→唯一且 ≤`APPLY_MAX_LEGS` 才經 `calwrites.zero_from_truth` 寫回。多腿、模糊、解不釋：`Refused … the camera's` |

重力只給板傾角（每姿態 2 個數），一個姿態約能點出一條腿；所以至少 2 個姿態，且「一腿」最可信。傾角看不到的滑（偏航、平移，≥3 腿）永遠不會被這層點名，由求解器的「解不釋」或相機接手。

## 門檻（量過，不是猜的）

| 常數 | 值 | 出處 |
|---|---|---|
| `slipsolve.CLEAN_DEG` | 1.0° | 乾淨校準靜止時的傾角底：REAL 0.4–0.7° |
| `slipsolve.SIGMA_DEG` | 0.4° | 一個姿態的傾角雜訊（holds 中位數 0.33°） |
| `slipsolve.MODEL_REL` | 0.10 | FK 模型誤差隨板傾角成長：真假說殘差為傾角的 6–18%，中位 7.5%；每姿態容許 hypot(0.4°, 0.10·傾角) |
| `slipsolve.PENALTY` / `LIKELY` | 15 / 9 | 真實樣態模擬（12 次/格）：一腿 11/12 對、0 錯；兩腿 4 對 3 錯；三腿 1 對 6 錯 → 只自動寫一腿 |
| `skiprule.LIMIT`（`host/cal/skiprule.py`） | 0.6° | 跳齒監看：曲柄逆著馬達走 |
| `imuturn.OK_DEG / APART_DEG` | 2.5° / 5.0° | 整圈搜尋：最佳須 ≤2.5°，其他選擇須 ≥5° |
| `zerocheck.SAFE_DEG` | 11.25° | 相機確認「沒有整圈錯」（半個齒距）；小於它的滑只算精度問題 |

四個寫入者的數字互不相干：這是已知債（見 issue「four zero writers」）。

## REAL 驗證（2026-12-11，felix，注入＝`cal zero --source manual` 讓校準與實體不一致）

- 腿 4 −25°：兩個姿態修到約 1°，無相機。
- 腿 3 +15°（D）：4 個姿態、25 s，`slip` 一腿 −13.3°（真值 −15），寫回後哨兵傾角 1.28°（殘差 1.7°）。估計誤差約 ±2°，與模型誤差同量級；精度交給相機。
- 腿 1 +8°（C2）：6 次探測後 `ambiguous`——[腿 1, −10.0°] 對 [腿 0, +9.6°]。無偏置的最小平方：腿 1 −8.06°（真值）成本 0.445，腿 0 +7.93° 成本 0.370。相鄰兩腿（同一角落）一升一降對板傾角的影響幾乎同向，差異落在偏航／平移，重力量不到。這是結構限制，不是調參可解；正確結局是交相機。
- 腿 2 +10°（A）：同樣兩腿模糊，估計偏差 −6.2 對 −10。
- 小滑也有傾角訊號時才會被偵測：一次注入沒生效（見下），所以「8° 偵測不到」的早先結論作廢。

## 陷阱

- `cal status` 讀的是檔案 rev；`zero.apply` 的 `expect_rev` 比的是 hub 記憶中的 rev。相機零位檢查寫 `zeros` 標記會讓檔案 rev +1，修復前記憶不跟（`host/calrun/zerocheck.py` `adopt_rev`）。症狀：注入被 `Refused: calibration rev N, the page has N+1` 默默拒絕，下一次求解就判「乾淨」。
- 模型誤差（FK、IMU 安裝、其他腿的殘餘）是常數＋傾角比例的混合；加一個常數傾角偏置參數會過擬合（腿 1 −11.4°），所以沒做。
- `cal restore` 只改檔，板子 ORIGIN 不變；還原之後要再 `cal zero --source manual`（truth＝讀數−注入量）。
