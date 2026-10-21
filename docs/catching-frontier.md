# Catch 的前緣（frontier）：能接住哪些球、被什麼綁住、怎麼推

Catch 的唯一參數是**球的初始位置**：在板心 (r, φ)、板頂上方 h 處靜止放手。本文記錄：可接集合的地圖、限制它的是什麼、用模型方法推前緣的結果。程式在 `catching/frontier.py`（跑）、`catching/variants.py`（主機是什麼）、`catching/compare.py`（比較）、`catching/trace.py`（單次時序）。總覽與機器極限在 [`catching.md`](catching.md)。

## 1. 方法

- **格點**：h ∈ {30, 100, 300, 1000, 2000, 4000} mm × r ∈ {0, 40, 80, 100, 120} mm × φ ∈ {0°, 30°}（腿每 120° 重複且鏡像，0–60° 涵蓋全板；r = 0 只取 φ 0）= 54 點，每點 n = 8 次抽樣 → 每顆球 432 次。球：golf、pingpong。
- **每次抽樣**（主機不選的東西，`frontier.draw`）：機器（驅動器與 G474 時脈、USB：seed）、相機延遲 10–40 ms、雜訊 0.2–1.0 px、**隱藏水平誤差 ±1.5°/軸**、球的 e ±0.05、μ ±50 %、Cd ±20 %。
- **配對**：每個變體跑同一組抽樣（seed 由點與次序定），差異是規劃器的，不是骰子的。差值的 CI = 配對 bootstrap（95 %，4000 次），比例的 CI = Wilson。`compare` 以 (球, h, r, φ, i, 該次 seed) 配對，所以 `--seed 1` 是新增抽樣。
- **算接住**：4 s 結束時球在板上（未出板緣、未穿板）。**超出驅動器極限一律算掉**（`trial.limits`）：馬達轉速超過 F5 上限、負載飽和 ≥ 20 ms、跟隨誤差 > 23° 超過 100 ms、跳脫。
- **品質**（只算接住的）：rest（球在板上、在平衡器目標 5 mm 內、50 ms 平均速度 < 50 mm/s 直到結束）、tilt_max、impulse_max；損失原因：limit:…、off the plate、no contact、hopping。
- **水平劑量**：`--level-scale s` 把抽到的水平誤差 × s（世界的，主機不知道）；s = 0 = 水平機器 = 「水平已知」的上限。
- 平台：多速率 plant（`balance/multirate.py`）。接觸起點同時看 MuJoCo 接觸力與球的穿透（gap ≤ 0）：多速率下 `p.d` 只在大步更新，短撞擊讀到 0 N。

## 2. 結果（每顆 432 次；Δ 為百分點，配對對 today）

**標題數字（608bc9a，432 次／球，Wilson 95 %）：bring-up 校準後（水平殘差 σ 0.023–0.05°，calib-sysid，docs/bringup.md §1–§3）預期接住 golf 94.9–96.5 %［92.4, 97.9］、pingpong 96.3–96.8 %［94.1, 98.1］**，與完全水平（96.5／97.0 %）配對差 −1.6 [−3.7, +0.2]～+0.0，不顯著；水平照抽（σ 0.866°）64.6／65.5 %。水平 σ 掃描（5a7c241，steer25_acc_half，同行為）：σ 0.1° 91.4／96.1 %、0.25° 82.9／90.5 %、0.5° 73.4／78.5 %（golf 在 σ 0.25° 未達 90 %，要 ~0.1°；校準給 0.023–0.05°，所以不綁）。剩下的 3–4 % 是 4 m 落下的撞擊飽和（力矩 × 3 也不消，見下）。重現：`uv run python -m catching.frontier --ball golf --level-scale 0.0577 -n 8 -j 8 -o design/out/catching/calib-golf`（雲端 ~15 min）。

**校準需求**（`uv run python -m catching.sensitivity design/out/cloud/7116811d/design/out/catching/sens-*`；σ 0.25° 的機器上一次動一個量、配對；容許 = 損失 ≤ 2 點且不顯著，跨 ~30 列不做多重比較校正；校準要做到約一半；7116811d 的列每列有 1–2 次 steer 的 asin 例外，已修，配對時剔除）：相機安裝位置 **0.5 mm**（0.25、0.5 mm 兩顆球都 ✓，692e476；1 mm −6.2／−5.3 點，最緊）；曲柄零點（歸零殘差）golf 0.5°、pingpong 0.25°（1° −7.4／−8.8）；相機安裝角 0.5°（1° −7.4／−4.4）；pose-0 高度 −1～+3 mm（−3 mm golf −3.7）；影格時間戳 ±2–5 ms；J0 0.5–2×、e 誤差 0–2×：不綁；固定延遲 5–60 ms：golf 全容許，pingpong 40 ms −5.3 [−8.6, −2.1] 但 60 ms −0.7（非單調，未定；實機無關：`ident.validate` 量延遲到 ≤ 0.03 ms，固定延遲誤差到不了 40 ms）。

**現行預設 = steer25_acc_half**（129b2b7 起是主機的 Catch、frontier 的 `--variant default`；與舊 steer25_acc_half 逐位元相同：18/18 次）。下表其餘列都已連程式刪除（today、today_blend、intercept、speed、acc、acc_half、acc_quarter、speed_low、walls、camera、lagged、wait／intercept／steer 等在 z 10/40/60），數字留作「試過沒進」的紀錄。另：steer25_acc_quarter 水平 golf 365/432，低於 acc_half 的 377–410（同為水平，不同版本）。A_PLAN 減半的代價：從靜止零撞擊 dock 的落高由 ~10 mm 降到 ~4 mm（10 mm 落下改成先 touch），在格點 h ≥ 30 mm 之下。

「Δ 同水平」= 對**同一水平劑量**的 today 配對（只看規劃器的效果）；「Δ 對 ×1」= 對水平照抽的 today（規劃器 + 水平一起）。

| 變體 | golf 接住 | Δ 同水平 [95 % CI] | pingpong 接住 | Δ 同水平 [95 % CI] |
|---|---|---|---|---|
| today（今天的 Catch，水平誤差 ±1.5°） | 44.4 % [39.8, 49.2] | — | 43.1 % [38.5, 47.8] | — |
| acc ×2（規劃加速度加倍） | 45.8 % | +1.4 [−1.9, +4.6] | 44.9 % | +1.9 [−1.6, +5.3] |
| camera 理想（1 ms、0.05 px） | 45.4 % | +0.9 [−2.5, +4.6] | 46.1 % | +3.0 [−0.5, +6.5] |
| speed（用滿 F5 上限） | 39.8 % | −4.6 [−8.1, −1.2] | 39.1 % | −3.9 [−7.6, −0.5] |
| walls（z 開到 6-D 極值） | 31.9 % | −12.5 [−16.0, −9.3] | 31.7 % | −11.3 [−15.0, −7.9] |
| acc_half（加速度減半） | 48.8 % | +4.4 [+1.4, +7.4] | （待 rq-k4） | — |
| speed_low（SPEED_SHARE 0.8 → 0.6） | 45.6 % | +1.2 [−2.3, +4.4] | 46.8 % | +3.7 [+0.2, +7.2] |
| intercept25（等在 z 25、側滑到落點） | 44.9 % | +0.5 [−2.8, +3.9] | 43.1 % | +0.0 [−4.2, +4.2] |
| steer25（側滑 + 每次觸板的轉向傾斜） | 55.1 % | +10.6 [+6.7, +14.6] | 57.9 % | +14.8 [+10.2, +19.4] |
| **steer25_acc_half**（cfe2320，含低跳規則；today 同版本 42.1 / 41.9 %） | **63.2 % [58.5, 67.6]** | **+21.1 [+16.9, +25.5]** | **66.7 % [62.1, 70.9]** | **+24.8 [+20.1, +29.4]** |
| today，水平誤差 × 0.5（Δ 對 ×1） | 51.9 % | +7.4 [+2.8, +12.0] | 55.3 % | +12.3 [+7.4, +17.4] |
| steer25，× 0.5 | 68.5 % | +16.7 [+12.3, +21.1] | 75.0 % | +19.7 [+15.0, +24.5] |
| steer25_acc_half，× 0.5 | — | — | 80.1 % [76.1, 83.6] | +24.8 [+20.1, +29.4] |
| today，水平（× 0；Δ 對 ×1） | 78.9 % [74.8, 82.5] | +34.5 [+28.5, +40.5] | 74.3 % [70.0, 78.2] | +31.2 [+25.5, +36.8] |
| **steer25_acc_half，水平**（268e114） | **94.9 % [92.4, 96.6]** | （無同版本 today × 0） | **96.5 % [94.4, 97.9]** | — |

對水平照抽的 today（規劃器與水平合計）：steer25 × 0.5 +24.1 / +31.9，steer25_acc_half × 0.5 pingpong +37.0，steer25_acc_half 水平 +52.8 [+47.9, +57.6] / +54.6 [+49.8, +59.3]（對 cfe2320 的 today，跨版本）。

版本：today 與消融在 f8f3730；acc_half、speed_low、today × 0 在 149ba65；steer25、intercept25 在 2ee1f1a；× 0.5 的 today/steer25 在 ec91035；steer25_acc_half 照抽在 cfe2320（與同版本 today 配對），水平在 268e114（cfe2320 的祖先：Catch 的差別只有 belief 欄位；268e114 照抽 65.5 / 66.9 %，同為低跳規則版，差在 main 的合併）。**today 的程式路徑在 main 的合併之間有變**：today 照抽 44.4 / 43.1 %（f8f3730）→ 42.1 / 41.9 %（cfe2320）；today × 0 golf 341/432（149ba65）→ 329/432（3e23007）。e357088 的 steer25_acc_half（低跳規則前）是 63.2 / 65.5 %、水平 91.4 / 94.2 %：低跳規則主要加在水平列。

**主機的板位姿信念**（`lagged`：讀 4 ms 前的 setpoint，即實板所在；cfe2320、432 次配對）：today 0.0 / 0.0（golf 250、pingpong 261 次的指標有微差，沒有一次翻轉），steer25_acc_half +0.5 [−1.6, +2.5] / −0.2 [−2.5, +1.9]：不綁前緣，維持 `command`。

持球預瞄（steer25 `--hold 0.5`，2ee1f1a）：對 today −1.2 / −1.4（不顯著），**對 steer25 −11.8 [−16.4, −7.2] / −16.2 [−21.3, −11.3]**：預瞄的側滑本身造成的飽和吃掉了 steer 的增益，持球時預瞄是負的。

**高度邊緣**（today，水平誤差照抽，r 0/40/80，每點 16 次）：golf 500 mm ~56 %、700 ~46 %、1000 ~29 %、1500 ~2 %；pingpong 500 ~79 %、700 ~65 %、1000 ~31 %、1500 ~8 %。即今天 ±1.5° 的水平下，可接高度（≥ 50 %）golf ≈ 0.5 m、pingpong ≈ 0.7 m。水平機器上 today 到 4 m 都 ~80 %（剩下全是飽和）。

## 3. 什麼綁住前緣

1. **隱藏水平誤差（主因）**。主機以為板水平、實際斜 δ：每次觸板把球往旁邊踢 (1+e)·v_rel·sin δ（1 m 落下 4.4 m/s 撞在 1.8° 上 → 0.22 m/s），幾次彈跳後滾出板緣。today 的損失 142/158 是 off the plate；水平時 today +31–35、steer25_acc_half +47–51。轉向（steer）每次觸板以 θ（學到的水平誤差）補償並把下次落點瞄回 home：off the plate 142 → 28（golf）。steer 對水平更敏感（× 0.5 就 +24–37）：它的 θ 學得到一部分，剩下的靠水平已知。
2. **驅動器飽和**（水平後剩下的）。今天的規劃加速度 A_PLAN 30 000 mm/s² 讓飽和佔 46–111 次；減半 → golf 46 → 4。放寬速度（speed）或 z 範圍（walls）都更差：它們讓規劃要更多，飽和翻倍。
3. **不是**：規劃加速度上限（acc ×2 不顯著）、相機（理想相機不顯著）、速度份額、z 牆。

**驅動器的代價**（`--world torque=3`：每個驅動器的力矩與功率上限 × 3，轉子與增益不變；0dbadf4／2542f41，432 次配對）：水平照抽 golf +1.4 [−0.2, +3.0]、pingpong +1.4 [−0.7, +3.5]（極限損失 102 → 93、82 → 69，多半改成滾出板）；水平 golf −0.2 [−1.6, +1.2]、pingpong +1.2 [+0.2, +2.3]。**驅動器不是瓶頸，水平誤差是**：同版本照抽 → 水平 golf 273 → 416（+33.1 [+28.7, +37.7]）、pingpong 283 → 418（+31.2 [+26.6, +35.7]）。水平時剩下的 16／14 次全是飽和，力矩 × 3 也一樣（golf 16 → 16，h 4000 佔 9–10 次）：4 m 落下的撞擊本身把伺服推過任何上限，不是規劃要太多。

## 4. 推前緣的方法（`catching/intercept.py`、`slide.py`、`steer.py`）

- **側滑（intercept）**：水平的板在接觸前側滑到落點正下方（`slide.py`：認證的側向可達表 `motion_space.json home.lateral`，`catching/lateral.py`；quintic 在每個高度都在可達內、側向 ≤ A_LAT、與 heave 合起來 ≤ 曲柄轉速份額）。heave 只在**帶**內規劃：板在整段側滑路徑上都可達的 z 區間；找不到新帶時沿用現行的帶與它的側滑（它在那帶裡驗過）。單獨用不加分（+0.5/+0.0）。
- **轉向（steer）**：每次規劃的觸板，法向傾斜 n = (v_des − v_l)/((1+e)·v_rel) − θ（|n| ≤ 4°），v_des 讓下次落點回 home；低跳（飛行 < T_HOME 0.2 s）瞄靜止，交給 Balance 置中（原本也瞄回 home：交棒時球還以 ~280 mm/s 滾、滑行中 Balance 的傾斜受限，h 300 r 100/120 水平時只接 8/16、6/16；改後 14/16、13/16，h 1000 不變 14、15/16）；觸板後由下一段飛行學 θ。每次新的 heave 規劃都重驗現行傾斜（轉速、可達），不過就緩回水平。
- **交棒**：Balance 的第一個姿態以 0.1 s 混入（host/catch.py BLEND）；側滑加 heave 的回 home 滑行帶前饋傾斜 a/g（板加速時球不動），滑行時間同時受 A_GLIDE 500 mm/s²、J_GLIDE 10⁴ mm/s³ 限（6 mm 在 76 ms 內滑完曾讓前饋 ±10°、2000°/s）。

**離 tick 規劃**（`catching/offtick.py`、`offwire.py`，`--planner proc|model|wall`）：規劃（每張影像的 `_plan`、持球的 `_aim`）送到 worker 行程，結果在 tick 邊界套用；在 `plan_delay` 後才到的丟掉（late），主機在呼叫後換掉了它改的東西就丟（stale），有一個在外時新的呼叫跳過（busy）。`proc` 等它回來立刻套用，與 tick 上規劃逐位元相同（`tests/test_offtick.py`）；`model` 依實測往返牆鐘時間在模擬時鐘上套用（即時主機的時序，與跑的 RTF 無關，所以在 oscar 以 `tools/rtf.sh` 跑）。要讓主機執行緒每 tick ≤ 1.25 ms，還需要：worker 先把待生效的計畫視為生效（否則重規劃承襲它的生效時刻，只剩 1.7 ms：stale 1177/2766 → 4）、管線上已見過的段落只傳鍵（`Wire`）、飛行預測在 worker 算、飛行濾波的傳播改 numba（`host/flightkernel.py`，閉式 F·P·Fᵀ，平台無關；Python 每 1 ms 子步 ~12 µs，球不見後一次 ~3 ms）、試驗前先暖 Balance 的核心並凍結 GC（`catching/tickwarm.py`）、球在場時延後自動 GC（一次完整回收 16–48 ms）。oscar、steer25_acc_half golf、54 次（7422897 之後）：model 接住 34 對 tick 32（配對 +3 −1），late 75 / ~2100，往返中位 4.2 ms、最大 18.8 ms；主機執行緒每試驗最大的 tick 中位 220 µs、p95 517 µs，52/54 < 1.25 ms，另兩次（3.8、1.5 ms）同試驗重跑兩遍 ≤ 462 µs（oscar 負載 3.4，另有其他 session 的模擬：排程雜訊）。tick 上規劃時，單次規劃最長 19 ms（oscar）／94 ms（雲端）就落在 tick 上。飛行濾波的改寫（7422897，末位元的數值變更）作用於**所有** Flight：Return（`host/returner.py`、`retlearn.py`、`extfeed.py`、`returning/early.py`）也受影響，它的配對 A/B 由 Return 做。非 tick 模式每個工作行程多一個規劃行程（峰值 ~0.1 GB，不含 plant）。

**側滑接球（羽球式）與拋球**（c0eb38e；golf，h 100–2000 × r 0/40/80/120 × φ 0/30，n 4 = 112 次，配對對同抽樣的落下）：預設 Catch 落下 78/112；側向拋 250 mm/s 向內 81（+2.7 [−4.5, +9.8]）、切向 69（−8.0）；500 向內 63（−13.4）、切向 48（−26.8）；1000 向內 6、切向 3（−64／−67）。today 同組：48、47、26、7、0、0、0。1000 mm/s 的損失多在落定後滾出板（向內 51 + 交棒後 21／106），落定側速多 ≥ 300 mm/s。**板跟著球走煞不住球**：滾動的球在板上，板的側向速度變化只把 2/7 傳給球的世界速度，板從靜止到靜止淨傳 0；只有傾斜減速（5/7·g·sinθ）。所以「側滑接球」變成傾斜上限的問題：落定後板常停在離 home 最多 120 mm 處，那裡 Catch 把 Balance 的傾斜限在 `glide_tilt` 3°（367 mm/s²，300 mm/s 要 123 mm 才停），因為 motion_space 只在 x = y = 0 認證傾斜錐。消融 `--spec glide_tilt=12`（j310–j321，2542f41，配對）**輸**：落下 golf −3.9 [−6.2, −1.9]、pingpong −6.0 [−8.6, −3.7]（極限損失 102 → 124、82 → 111：偏心處傾斜更大，驅動器飽和）；拋球 500 −2.7／−3.6、1000 0／−0.9。3° 留著，不做偏心基座的傾斜錐認證。落下的上限：落定後滾出且落定 ≥ 50 mm/s 的全救回也只有 golf +4.6、pingpong +8.3 點。

## 5. 過程中修掉的假象（數字以修後為準）

- 接觸只看 `p.d` 的接觸力：高落下判成 no contact = 掉（多速率下 `p.d` 只在大步更新）。
- 側滑找不到解時 `cruise`：板以原速一直滑出工作空間，主機在不可達姿態上保持 q，回到可達時一 tick 跳 ~70°（1e5 rpm）。改為煞停。
- heave 帶沒涵蓋煞停點、Catch 自己的重規劃沒帶：板在 r 45 時 z 爬到 76，超出 IK。改為帶持續、涵蓋整段側滑。
- 持球偵測在低跳頂點誤判（球像被拿著）→ 板去追球的起點。改為：自上次重新武裝起碰過板的球不算持球。
- 前饋傾斜與轉向傾斜加在交棒混合之外：一 tick 內 0.8° 階躍、傾斜加倍。移進 `_next`。

## 6. 待做

- 同一版本（含 e357088 之後）重跑整張表：st、ck、j43–j65 列；`today_blend`（交棒混合用在 today）。
- 感測階梯（外部三相機 ext3…ext3_listed、魚眼 fish160/180、oracle 告知釋放）× 水平 0/照抽：`cs`、`fs` 列。外部相機看得早，但 1 m 以上的損失主要是水平，預期水平照抽時增益小。
- **線上水平估計**（Return 的 `host/level.py` EKF，3 次接觸 ±0.05°；`Host.trim`）：Catch 用 `trims` 開啟後，用同一張表量「照抽水平 + 學習」離水平上限（91–94 %）多近。
- 離 tick 規劃的舊 A/B（下段的 34 對 32）有混雜：acc_half 是在試驗行程裡改模組常數，spawn 的 worker 沒有，worker 用 A_PLAN 30 000 規劃。129b2b7 改成常數後重跑（b8d9451，golf 54 次，model 在 oscar、tick 在雲端）：model 34 對 tick 32（配對 +2 −0），late 36、stale 3、busy 88，往返中位 4.4 ms、最大 16 ms；主機執行緒每試驗最大 tick 中位 286 µs、p95 1.7 ms，4/54 > 1.25 ms（最大 4.7 ms；oscar 負載 4.3），這四次單獨重跑 222–389 µs、結果相同：排程雜訊。即時 session 已用 `model`（模擬時鐘與牆鐘脫鉤：`wall` 會讓接球時序隨 session 的步調變，已刪）；實機主機到時要的是牆鐘套用與排程隔離（獨占核心／QoS）。
- 主機在不可達姿態保持 q、回到可達時一步跳過去：實機上是階躍命令（主機的後續工作）。

## 7. 重現

```bash
uv run python -m catching.frontier --ball golf -n 8 -j 8 -o design/out/catching/x   # 預設 Catch 一列（--world、--latency、--de-scale：校準誤差，catching/worlderr.py）（雲端：tools/cloud-batch.sh，~15 min @ 8 workers）
uv run python -m catching.compare <目錄或 frontier-*.json …> [--base default] [--json out.json]   # 配對比較、CI、損失原因、h × r 地圖
uv run python -m catching.trace --level-scale 0 --ball golf --h 300 --r 120   # 單次的 10 ms 時序
SP2_LOCAL=1 sh tools/rtf.sh uv run python -m catching.frontier --ball golf -n 1 -j 1 --planner model -o design/out/catching/offtick   # 離 tick 規劃的時序（牆鐘相關：只在 oscar；tick 對照組是純模擬，走雲端）
```
需要 `motion_space.json home.lateral`（預設 Catch 的側滑）：`uv run python -m catching.lateral -j 16`（雲端 ~31 s）。
