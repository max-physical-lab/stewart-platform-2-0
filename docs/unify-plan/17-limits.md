# 17. 動作路徑上的限制與預設（稽核，X63）

> 唯讀稽核 + 本文件。沒有改任何程式。來源：`origin/train-step6` 550a08c8（limits-audit 從它切；行號指 train-step6）。
> 使用者方向（經 Master）：「先不要太強硬的預設一些 limit，因為那些是超參數；第一性原理思考為什麼要定義一些標準或上限。」

## 分類（每個限制只放一類）

- **(a) 保護不可逆的東西，且由實體量導出**：要寫出量、在哪裡量的。
- **(b) 證據的有效條件**：不滿足就不能下結論（不是保護硬體）。
- **(c) 異常偵測器**：殘差對照量測到的雜訊分布；觸發時的動作是停下來診斷。
- **(d) 無理由**：超參數已經硬化成限制。替換建議：由量測導出，或刪掉。

每一列都附：來源（file:line，引入的 commit）、導出（或說明為什麼沒有）、證偽測試（什麼量測會證明它是錯的）、替換（只對 (d)）。

## 主體：限制表（36 列）

| # | 限制（值） | 來源（file:line · commit） | 類 | 導出／為何沒有 | 證偽測試 | 替換（僅 d） |
|---|---|---|---|---|---|---|
| 1 | `SPEEDS = (60, 250)` deg/s，曲柄峰值上限（驗收用） | `host/accept.py:26` · f43dee02（M7） | d | 250 是測試點，不是物理上限。物理上限是 `w_max = min(rpm_max·RPM/N, …)`（`host/plan.py:88`），不是 250。 | 在 emu 跑 250 deg/s 的 roundtrip，量得的峰值若達不到 250 而被 plan 的 w_max 綁住，就表示 250 只是無效的測試點。 | 刪掉常數；驗收在 plan 導出的峰值上跑，並報告綁住它的限制（M2a 已規劃）。 |
| 2 | `vmax` 預設 250 deg/s（M3 提案） | `docs/unify-plan/16-motion-control.md:17`（提案，尚未進程式） | d | 無導出。「單一常數」是品味，不是物理。 | 同上：正確的上限應由 w_max 與扭矩 ceiling 決定，不應由一個預設值決定。 | 不設預設值；`move` 缺 vmax 時回報 plan 的峰值，而不是 250。 |
| 3 | `TORQUE_SHARE = 0.8`（plan 的加速度／功率上限比例） | `host/plan.py:45` · 83de7c34（2026-10-17） | d | 註解：「其餘是伺服的回授餘裕（延遲、腿間偏差、模型誤差）」，但這三項沒有一項被量過；0.8 是挑的。 | 在 emu 上掃 0.6–1.0：若追蹤誤差（deficit）在 0.8 以下完全不變，0.8 就沒有根據；若在某點之後誤差急增，那個拐點才是導出值。 | 由量測的追蹤 deficit 與 ceiling 的比值導出餘裕；量不到就刪掉比例，改用量測的誤差作為裕度。 |
| 4 | `OMEGA = 25` rad/s（串流 filter 的追趕率） | `host/setpoint.py:38` · 83de7c34 | d | 註解：「~0.19 s to settle on a released slider」——是手感的數字，不是從伺服頻寬或 budget 導出。 | 量 slider 釋放後的穩定時間；若 0.19 s 不是 OMEGA 決定的（而是伺服的 ω_n 決定），OMEGA 就只是個旋鈕。 | 由伺服閉迴路頻寬（伺服擬合的 ω_n）導出，或直接用 budget 的 W 當上限。 |
| 5 | `REFRESH = 8e-3` s（budget 重算間隔） | `host/setpoint.py:43`（REFRESH；緊接其上的註解） · 83de7c34 | a | 導出：「crank rates overrun W by the change of J in between: 2 % at 8 ms on a fast stream」——量到的 overrun 與間隔的關係。保護的是 W（RPM 上限）不被超過。 | 在其他速度與姿態重量 overrun：若 8 ms 處不是 2 %（例如高速或遠離中心時更大），間隔要改。 | 無需替換；若 overrun 在別處超過 W 的 2 %，改為 overrun 的上界導出間隔。 |
| 6 | 串流預算 `W = min(w_max, 0.5·a_max/chatter, √(0.5·p_max/(ratio·chatter)))` | `host/streambudget.py:93` · 4fb75aa2（2026-10-19） | a（三項）＋ d（0.5） | 三項各自導出：`w_max` 的物理部分是 `rpm_max·RPM/N`（`host/plan.py:88`，伺服擬合）；`0.5·a_max/chatter` 是「一半的加速度上限留給顫振」（docstring 80–82 行），chatter 是伺服量到的顫振係數；`√(0.5·p_max/(ratio·chatter))` 是功率版本，同一個保留。**0.5 是留給顫振的份額，沒有量過顫振實際吃掉多少扭矩，屬 (d)。** | 量顫振的實際扭矩份額：若實測低於 0.5，W 偏保守；若高於 0.5，W 會讓顫振超過 chatter 預算。掃 0.3–0.7，看 W 與實測 overrun（第 5 列）的關係。 | 0.5 改為量到的顫振扭矩份額的上界（p99 加餘裕）。 |
| 7 | 串流 W = 127.6 | 不是常數：第 6 列公式在當前 budget 下的值（Master 提供，來源 `host/streambudget.py:93`） | 無（它是第 6 列的值） | 沒有獨立導出；它隨 a_max、p_max、chatter 與 w_max 變。 | 用同一組伺服擬合重算 W：若不是 127.6，記錄的值過期。 | 無；它的來源是第 6 列。 |
| 8 | FRAC 0.85（Master 的 real-machine runner 的 edge 比例） | 樹內沒有。Master 的 felix `~/tmp/sp2/edge.py`、`rtrun.py`，目標在 `wc.json`。已撤為 guard：Master 的 `errslack.py` 量到 z+ 離路徑 7.7 mm > slack 6.6 mm | d → a（替換） | 原值 0.85 沒有導出，且被 errslack 證偽為 guard。替換：per-axis FRAC，由 `slack(pose) ≥ 預測的離路徑誤差` 導出（Master 寫在 felix `~/tmp/sp2/wc-frac.json`）。 | 在 z+ 離路徑 7.7 mm 的姿態，新的 per-axis FRAC 應在該軸拒絕；若仍通過，替換無效。 | 以 per-axis FRAC（slack 導出）取代 0.85；本身類 (a)。 |
| 9 | `EASE = 0.8` s（暫停／續行的 ease） | `host/crankrig/run.py:22` · 565f4d45（P1.7a；舊版在 legsd `host/legs/run.py:24,78`） | d | 註解只說「s」，沒有推導。ease 應由伺服允許的加速度決定：t_ease ≈ v_peak / a_max。 | 在 emu 上量停止後的 jerk：若 0.8 s 不讓 jerk 落在量到的 a_max 內，0.8 就錯了。 | 導出：`t_ease = v_peak / a_max`（a_max 來自伺服擬合）；或刪掉 ease，用 plan 的 min-jerk。 |
| 10 | `HOLD_ERR = RAMP_ERR = 4.0` deg（腿讀回偏離指令 → Stop） | `host/crankrig/crankmap.py:17` · b32ee4ea（從 `host/legs/safety.py` 搬來） | c | 這是異常偵測器（殘差→停止→診斷），但 4° 沒有對照雜訊分布：沒有量過讀回殘差的 σ。 | 在靜止保持的 run 上量殘差分布：若 4° 是 >100σ，偵測器太鬆（靜默）；若 σ 在某段變大，4° 會誤觸發。 | 由 held-run 的殘差分布導出：閾值 = k·σ（k 由誤報率決定）；觸發時動作不變：停止並診斷。 |
| 11 | `MIN_TRAVEL_DEG = 5.0`（腿進入 lag 平均的條件） | `host/accept.py:33` · 17f1986d（M7 review 2） | d | 註解：「a still leg's delay is noise」。但 X47 的逐腿峰值規則（`MIN_PEAK_LEG`）已經排除不動的腿；5° 是多餘的。 | 找一條「行程 ≥ 5°、峰值 < 13.7 deg/s」的 run：若它的逐腿 lag 與 X47 規則一致，5° 無作用。 | 刪掉；由 X47 的逐腿峰值規則單獨決定。 |
| 12 | `MIN_PEAK = 10` deg/s（run 層級）| `host/tapestat.py:21` · 0909da62（P2.4a） | d | 沒有導出。X47 之後，逐腿規則會給出「沒有腿夠快」的 None，run 層級的 10 變成重複的閘。 | 比較 run 層級閘與逐腿閘在 W-B 與 26 個 provenance run 上的結果：若沒有 run 只因 10 而 slow，閘就是冗餘的。 | 刪掉；run 慢＝沒有合格的腿（`delay_legs` 為空）。 |
| 13 | `MIN_PEAK_LEG = COUNT_DEG / FINE_STEP` = 13.7 deg/s（X47） | `host/tapestat.py`（COUNT_DEG = 360/2¹⁸、FINE_STEP = 1e-4 s）· 1fc91d68（X47） | a | 導出：一個編碼器計數（0.001373°，18 位元，run 的讀回步長即其整數倍，實測於 roll+ run）每一個 0.1 ms 搜尋步。低於它的腿，其延遲擬合是量化讀回的偏差，不是估計。 | 換一個編碼器解析度或搜尋步；W-B 的 25 個 run 中，移動腿在 10–14 deg/s 之間的 run 若 lag 與自己的 lag 不一致，門檻就錯。 | 無（已導出）。 |
| 14 | `MAX_DELAY = 0.060` s（延遲搜尋範圍） | `host/tapestat.py:22` · 0909da62 | b | 有效條件：搜尋範圍內要包含真實的 lag。沒有寫出 60 ms 怎麼來的；量到的逐腿 lag 是 10.9–14.8 ms（W-B），66 個 provenance run 的逐腿 lag（新規則）約 11.8–14.6 ms。 | 若某 run 的最佳 lag 貼在 60 ms 邊界上，表示範圍不夠；反過來，全部 run 的 lag 都遠小於 60 ms 時，範圍可以縮。 | 導出：`MAX_DELAY = 3 × max(觀測到的逐腿 lag)`，並在邊界處報告 flag。 |
| 15 | `WRITE_TIMEOUT = 0.005` s（非真機埠的寫入等待） | `host/linkio.py:26` · 2f92ba1c（link-safety 1） | d（註解有部分導出） | 註解：tick 1.25 ms，CDC 寫入 ~0.1 ms。5 ms 是挑的（4× tick）。 | 在 emu 量寫入時間的 p99：若 p99 ≪ 5 ms，閾值太鬆（會把真的阻塞當延遲）。 | 導出：`k × p99(寫入時間)`，k 由誤報率定。 |
| 16 | `REAL_WRITE_TIMEOUT = floor((FW_SILENCE_S − WORST_LOOP_GAP_S)/2, 0.01)` ≈ 0.08 s | `host/linkio.py:34` · b1ec1b1c（X43） | a | 導出：G474 在 `FW_SILENCE_S` 的主機靜默後保險（R38）；最壞迴圈間隔 `WORST_LOOP_GAP_S` 量到的；「一半」是安全係數（(d) 的部分）。 | 真機上 USB 寫入停頓超過 80 ms → G474 的靜默計時器會先到；量 `WORST_LOOP_GAP_S` 的最大值是否仍小於 `FW_SILENCE_S` 的餘量。 | 「一半」由 X43 的 `write_stall_max_ms` 量測導出（餘量的分數）。 |
| 17 | `LINK_TIMEOUT = 0.05` s（沒有 STATUS 就是斷線） | `host/linkcore.py:25` · 4f14df67（link-safety 2） | a（週期部分）＋ d（40） | 註解：「40 of the G474's 1.25 ms reports」。週期 1.25 ms（800 Hz STATUS）是實體量；40 個週期是挑的容忍度。 | 量 STATUS 的最大缺口：若缺口的 p99.9 超過 50 ms 而沒有斷線，就表示 40 太緊；若遠小於，太鬆。 | 導出：`LINK_TIMEOUT = k × max(量到的 STATUS 缺口)`，k 由誤報率定。 |
| 18 | `REPLY_TIMEOUT = 0.5` s（POWER／CONFIG 的回覆） | `host/linkcore.py:26` · 4f14df67 | d | 沒有導出。 | 量 POWER／CONFIG 的回覆延遲 p99：若 p99 ≪ 0.5 s，閾值無用；若接近，會誤斷。 | 導出：`k × p99(回覆延遲)`。 |
| 19 | `ENABLE_TIMEOUT = 6.0` s（crank rig 的 Enable） | `host/crankrig/engine.py:29` · 565f4d45 | d | 有實體參考：firmware 的 CLEAR 等待 ~1.4 s（`host/firmware.py:57` 註解：「wait ~1.4 s」）。6 s 是 4× 那個值，沒有寫出。 | 量 Enable 的成功時間分布；若 p99 ≈ 1.5 s，6 s 只是拖慢失敗的偵測。 | 導出：`CLEAR_WAIT + k × σ(enable 時間)`。 |
| 20 | `RELEASE_TILT = 5.0` deg（roll/pitch 超過就不准 release） | `host/powerrules.py:20`（`host/realsession.py:44` 重複定義）· 57a84dcd（P1.1a） | a | 保護的是「平台會掉下來」。註解給的證據是 1° 時從 23° 掉 65 mm，不是 5° 的證據。導出應為：會掉的傾角 θ_crit（重力力矩超過保持扭矩的那個角）。 | 在 release 測試中量 3°、5°、8° 的掉落距離：θ_crit 應該落在 5° 的一側；若 3° 也掉，5° 不夠。 | 導出 θ_crit = arcsin(τ_hold / (m·g·r)) 形式，τ_hold 來自伺服 p_max，m 來自 CAD。 |
| 21 | `TH_MIN, TH_MAX = 0, 95` deg（曲柄範圍，crank rig） | `host/crankrig/crankmap.py:18` · b32ee4ea | a | 導出：曲柄的機械範圍（full space 的 q 範圍：−2.5…+1.5 rad，見 `host/linkcore.py:27` 註解；幾何由 CAD 與 IK 給出）。 | 以 IK 求整個 space 的曲柄 q 範圍，與 95 比較；若 space 內有 q > 95°，範圍會誤拒合法姿態。 | 由 space 的 q 範圍（`motion_space.json`）導出，不是手寫。 |
| 22 | `Q_MAX = 3.0` rad（曲柄角超過即視為 bug） | `host/linkcore.py:27` · 4f14df67 | b | 有效條件：full space 的曲柄範圍是 −2.5…+1.5 rad；3.0 是那個範圍外的兩倍，任何 q > 3 都不是姿態。 | 找出 space 內最大的 abs(q)（`motion_space.json`）；若它接近 3.0，邊界有效性會被打破。 | 導出：`Q_MAX` = motion_space 內 max abs(q) 加寬裕（同第 21 列）。 |
| 23 | `MOVE_PEAK_MAX = 15` deg/s、`TRIM_PEAK = 60` deg/s、`PEAK = 7` deg/s（`verbs.py` 的預設 move 速度） | `host/crankrig/crankmap.py:19,21`、`host/crankrig/verbs.py:15` · b32ee4ea、565f4d45 | d | 沒有導出。`PEAK = 7` 是預設速度（不是上限）；`MOVE_PEAK_MAX = 15` 是 ctl 指令的上限，理由只寫「the fastest move」。 | 量 move 的實際峰值與 plan 的 w_max；若 15 從未被 ctl 超過，它只是多餘的閘。 | 刪掉預設 PEAK；上限改為 plan 導出的峰值（同 1）。 |
| 24 | `RUN_PEAK = 600` deg/s（run 上限） | `host/crankrig/crankmap.py:20` · b32ee4ea | d | 沒有導出。 | 同 1：量 run 的峰值與 w_max。 | 由 w_max（drive 的 rpm_max·RPM/N）導出。 |
| 25 | `HZ = 200` loop 頻率；`OVERRUN = 1.5`（週期超過 1.5× 即 overrun） | `host/crankrig/engine.py:28`、`host/crankrig/looptime.py:14` · 565f4d45 | c（OVERRUN）、d（HZ 是選定的頻率） | OVERRUN 是異常偵測器（週期 vs 名義值），沒有對照量到的週期雜訊分布。 | 在空閒與負載下量迴圈週期的分布：1.5× 若在 p99.9 之外，它是誤觸發或漏觸發。 | OVERRUN 導出為週期分布的 p99.9 外推；HZ 保留為設計選擇（它不是限制）。 |
| 26 | `MOVE` 的 `MOVE_TIMEOUT = 60` s（驗收） | `host/accept.py:36` · f43dee02 | d | 註解：「the longest roundtrip at 60 deg/s is ~3 s」，所以 60 是 20×。 | 量驗收的 move 時間分布；若 p99 ≈ 3 s，60 s 只會讓失敗晚被發現。 | 導出：`k × p99(驗收 move 時間)`。 |
| 27 | `LAG_SAMPLES = 2`（lag 的容許＝基準＋2 個 host 取樣週期） | `host/accept.py:35` · f9099a23（M7 follow-up） | a（量化部分） | 註解：「one quantization step per side (16 §5)」：STATUS 量化一步（1.25 ms）每側，取兩側。 | 量 lag 的量化步：若讀回的 lag 誤差 > 2 個取樣週期，容許不夠。 | 無（已由量化導出）。 |
| 28 | accept 的 pass 判準：`max_err ≤ pin` 且 `lag ≤ pin_delay + tol` | `host/accept.py:102–106`（pin 來自 `host/accept_motions.json`，X47 改寫） | c（不完整） | pin 是 52 或 14 個 run 的 **極值**（worst run）。以極值當閾值，而沒有雜訊分布：每個新 run 都有約 1/53 機率超過 pin，等於固定的誤報率，而不是量測的。 | 用同一批 run 的 leave-one-out：每個 run 對其餘的 pin 是否會被判 fail；誤判率就是證據。 | 改為分布的上界：`pin_max = p99(max_err) + k·σ`，k 由誤報率定；pin 的 worst run 保留為參考。 |
| 29 | 驗收的 pins 本身（X47 改寫後：roundtrip delay 12.772、max 2.497；sequence delay 12.73、max 0.651） | `host/accept_motions.json`（X47 的 `x47` 欄保留舊值 13.0／2.707、12.73／1.637） | 資料 | 不是限制，是基線。它們只在它們的規則下有效（規則見 `x47` 欄）。 | 用同樣的 66 個 provenance run 重算：舊規則須重現舊值（已驗）；新規則的值須重現新值（已驗）。 | 見 28。 |
| 30 | 碰撞間隙 `CLEAR = 1.5` mm（不接觸的零件的最小間隙） | `space/collide.py:46` · f47d303c | d | 註解：「deliberate gaps are 2 mm」。1.5 是低於設計間隙的挑選值，沒有量過製造公差。**使用者在 2026-10-23 裁定 margins 保持（CLEAR 1.0 會給出 13.75° 自身傾角）；沒有新證據前不改。** | 量列印與組裝的公差（同一零件 n 次）：若 σ 與 1.5 mm 差一個量級，1.5 就是錯的。 | 導出：`CLEAR = k·σ_print + 組裝公差`；在新證據前保留（使用者的裁定）。 |
| 31 | 操作誤差 `ERR = {e: 1.5 mm, rho: 150 mm/rad}` | `space/error.py:31` · e4f87d4e（2026-10-20；註解：「tracking measured in the sim (0.9–1.5 mm at a 12° balance tilt)」） | a（e）＋ d（rho） | e 的來源是模擬量到的追蹤誤差（0.9–1.5 mm）；**rho 150 沒有寫出來源**，屬 (d)。 | e：real 上的追蹤誤差若大於 1.5 mm，動作空間過於樂觀。rho：在有傾角的姿態量旋轉的操作誤差。 | **依 Lane E 的 M8 擬合**（真機殘差）替換 e 與 rho，這裡只交叉參照，不另定義。 |
| 32 | 不接觸的穿入容許 `SINK_MM = 2.0`、`REST_MM = 0.5` | `balance/through.py:22` · 6e78351b（contacts 修正） | c | 異常偵測器（穿入深度 vs 接觸模型）：沒有對照穿入的雜訊分布。 | 在接觸模型的參考解上量穿入深度分布：2.0 mm 若在它的 p99.9 內，會漏報；若遠大於它，會誤報。 | 導出：SINK = 參考解穿入深度的 p99.9（同一接觸模型，無新量測）。 |
| 33 | `STALL_ERR` 129°、`STALL_TIME` 0.202 s（firmware 的 stall 偵測門檻） | `host/fwboot.py:43` · 量測（firmware） | a | 屬 firmware 的硬體事實；不是 motion path 的限制，不列入結論。 | — | — |
| 34 | `FW_FOLLOW_WIN` = 0.3 s（firmware 的跟隨窗） | `firmware/g474/core/fw_cfg.h:108` | d | 註解只給「s」，沒有導出；它保護的是「驅動器有沒有跟上 F5」，應由伺服的 settle time 導出。 | 量 F5 之後驅動器的跟隨時間分布。 | 導出：`k × 量到的 settle time`。 |
| 35 | legsd 的 8° 閘（Master runner 傳入的 `gate`） | `host/crankrig/crankmap.py:48` `err_limit(ramp_legs, leg, phase, gate)`（b32ee4ea；原在 `host/legs/safety.py`）。`gate` 是 run 的參數（`Start.gate`），None＝只記錄不停；runner 另以「該腿扣掉自己的 lag 後的誤差 ≤ 4°」自我閘（`HOLD_ERR`／`RAMP_ERR` = 4.0，`crankmap.py:17`） | c | 這是 (c)：殘差 → Stop → 診斷。8° 與 4° 都沒有對照殘差的雜訊分布；它們是挑的數字。 | 同第 10 列：量 held／ramp 的殘差分布；8° 與 4° 都要由 σ 與誤報率導出。 | 閾值 = 殘差的 p99.9 加 k·σ（k 由誤報率定）；觸發動作不變：停止並診斷。 |
| 36 | DEPTH_WIN = 40 STATUS（50 ms）、UNDO_WIN = 80 STATUS（100 ms） | `host/rtt.py:34–35`（branch `x47b-rtt`，f000dea2；Lane A 的 X58） | c | (c) 的異常偵測：STATUS 的 depth 上升是抖動還是丟失。DEPTH_WIN 的 50 ms 與 `link_timeout` 的 50 ms 同量級，並撐得過 50 ms 的停頓（Master 的量）。UNDO_WIN 的 100 ms 對應 `ARM_STATUS` 註解的管道填滿時間（一個延遲）。 | 量 USB 寫入停頓的分布（X43 量到 5.0／6.3 ms；需要更長停頓的量測）：若 p99.9 停頓超過 50 ms 而 depth 仍誤判為丟失，DEPTH_WIN 太小；若 50 ms 內有真實丟失被忽略，太大。 | 以量到的停頓分布導出：DEPTH_WIN = p99.9(停頓)；UNDO_WIN = 量到的管道延遲。觸發動作：計為丟失並診斷（不靜默）。 |

## 交叉參照

- **ERR（第 31 列）**：依 Lane E 的 M8 擬合（真機殘差）替換。本文件不另定義。
- **MIN_PEAK_LEG（第 13 列）**與 **X47**：已在 `docs/unify-plan/14-deviations.md` 的 X47 節。
- **accept pins（第 28、29 列）**：X47／X61 改寫，見 `host/accept_motions.json` 的 `x47` 欄。

## 結論（給 Master）

- **(a) 已導出**（FRAC 的替換也屬 (a)，第 8 列）：MIN_PEAK_LEG（第 13 列）、REFRESH（第 5 列）、LAG_SAMPLES（第 27 列）、REAL_WRITE_TIMEOUT 的餘量部分（第 16 列）、TH_MIN／TH_MAX（第 21 列，幾何）、RELEASE_TILT（第 20 列，類 a，θ_crit 的導出尚未做）、ERR 的 e（第 31 列，待 M8）。
- **(b) 有效條件**：MAX_DELAY（第 14 列，導出待做）、Q_MAX（第 22 列）。
- **(c) 異常偵測器、缺雜訊分布**：HOLD_ERR／RAMP_ERR 4°（第 10 列）、legsd 8° 閘（第 35 列）、DEPTH_WIN／UNDO_WIN（第 36 列）、OVERRUN 1.5×（第 25 列）、accept 的 pass 判準（第 28 列）、SINK_MM（第 32 列）。
- **(d) 應刪或改導出**（W 的 0.5 半值，第 6 列）：vmax 250 與 SPEEDS（第 1、2 列）、TORQUE_SHARE（第 3 列）、OMEGA（第 4 列）、W 的 0.5 半值（第 6 列）、EASE（第 9 列）、MIN_TRAVEL_DEG（第 11 列）、MIN_PEAK（第 12 列）、WRITE_TIMEOUT（第 15 列）、LINK_TIMEOUT 的 40（第 17 列）、REPLY_TIMEOUT（第 18 列）、ENABLE_TIMEOUT（第 19 列）、MOVE_PEAK_MAX／TRIM_PEAK／PEAK／RUN_PEAK（第 23、24 列）、MOVE_TIMEOUT（第 26 列）、FW_FOLLOW_WIN（第 34 列）、CLEAR 1.5（第 30 列，使用者裁定保留，沒有新證據前不改）、ERR 的 rho 150（第 31 列）。
- 沒有改任何程式碼。替換建議都只是提案，等你分派。
