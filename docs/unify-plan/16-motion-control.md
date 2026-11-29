# 16. 連續與離散運動控制（協調者，2026-11-29 12:1x）

> 使用者目標（經 Master）：「最終目標是打造好用的連續、離散控制」——經 `host.server`，sim／emu／real 同一組 verb（一個擁有者、verb 表只一張、安全只一處）。本檔把 Master 的分類（A 合約、B 時間律、C 分支與驗收、D 實機鏈路前置）排成步驟 M1–M9、指派 lane、標出要實機時窗的項目。進度記在 00-README §13，偏離記在 [`14-deviations.md`](14-deviations.md)，lane 指派記在 [`15-roster.md`](15-roster.md)。

## 0. 已查到、決定排程的事實

| 事實 | 位置 | 影響 |
|---|---|---|
| `host/plan.py` 在 155 檔簽章 closure 內（`tools/closure-guard.py`，roots `rl/fit.py` 等） | `plan_move`、`budget`、`plan_path` | 改速度上限的語意（M3）或換時間律（M6）**只能在 stamp day**；跟 SD2（X44）綁同一個 stamp day「SD-motion」 |
| `host/motion.py` `move(start, target, speed, t0, via=())` 已經走 `plan_path` 過多個 waypoint、每點靜止 | `host/commands.py:208` 只給 safety 的 escape 路徑用 | 離散序列（M2）主要是 verb 接線＋逐段認證，不是新規劃器 |
| `streambudget.py`、`scripts.py`、`realscripts.py`、`motion.py`、`setpoint.py`、`commands.py`、`verbtable.py` 都不在 closure | — | M2、M4、M7 不需 stamp |
| `scripts-motion`（1e425c02，23 commits）疊在 Lane A 的舊 tip 上（diff 對 main 103 檔，多數是 Lane A 的） | Master 的分支 | 列車上 main 後才 rebase，只留它自己的 commit（X48 的規則） |
| 現行 `move.speed` = plan 的 T_min 的比例；scripts-motion 的 `script` 用 `vmax`（deg/s） | 12 §3.3 | 兩個旋鈕、兩種語意 → M3 合一 |

## 1. 決定（含理由）

1. **速度旋鈕：`vmax`（deg/s，曲柄角速度上限），預設 250，單一常數**（放在 rig／spec 的單一來源，`test_single_source` 管）。`move`、`script`、`stream` 同名同義；物理上限（rpm_max、Dynamics 的轉矩／功率）照舊在其下。`move.speed`（比例）刪除，不留別名。理由：使用者要一個可調上限、不要其他臨時限制；deg/s 對任何以關節角驅動的機構（手臂、狗、雲台）都有意義，比「T_min 的比例」通用；比例的意義隨路徑變，使用者無法推理。
2. **離散序列：`move` 的 `target` 接受一個 pose 或 pose 的列表，不加新 verb**；加 `hold?:num`（每點停留秒數，預設 0）與 `blend?:bool`（預設 false＝每點靜止）。每一段都經 `safety.move`／`Space.path` 認證，整條序列先全部認證過才開始動（一段不過就整條拒絕，回報第幾段、被誰擋）。理由：catalog 規則是一張 verb 表；ROS `FollowJointTrajectory` 與 MoveIt 的慣例都是「一個動作接受 waypoint 列表」；整條先認證是安全只一處的直接推論。`blend=true` 要等 M6 的時間律（過 waypoint 不停，需要路徑參數化，TOPP-RA 的主場），M2 先交 `blend=false`，`blend=true` 在 M6 判定前回 `refused: not yet`。
3. **腳本只一個註冊表**：`host/scriptreg.py`（名稱 → 產生器＋參數 schema＋說明），sim、emu、real 共用；產生器只輸出 pose(t)（純函式），認證與執行走同一個 owner 路徑（`realscripts.certified` 的做法推廣到 sim）。`scripts.SCRIPTS` 與 `realscripts.REGISTRY` 刪除，`hello.scripts` 從註冊表列出。scripts-motion 的 wave／brown／chirp 進註冊表。理由：最便宜的機器（sim）要能跑每一個腳本；兩張表是 12 §3.3 自己標出的債。
4. **時間律先量、後換（M5、M6）**：TOPP-RA（Pham & Pham, T-RO 2018，`toppra`）對給定路徑在速度／加速度／轉矩限制下時間最佳；Ruckig（Berscheid & Kröger, RSS 2021，`ruckig`，MIT）做線上、限 jerk、多軸同步、目標會變的串流。**採用門檻事先定**：TOPP-RA 要在 C2 的動作集上中位數時間縮短 ≥ 20%，峰值轉矩份額不超過 `budget`，在 plant 上的追蹤誤差與齒輪箱激振（jerk 譜在 SERVO42D 模型上）不比 min-jerk 差；Ruckig 要能取代 `streambudget` 的自寫部分、邊界遵守與延遲不差。達不到就不換，並把數字寫進本檔。注意：TOPP-RA 是二階（不限 jerk），研究必須量 jerk，必要時用 TOPP-RA 定時間＋Ruckig 平滑。
5. **legsd 不修**（X41 的 EASE-from-rate-0）：P1.10 就退役；只確認 `host.server` 的 real 路徑沒有對等的東西（M1）。

## 2. 步驟

| 步 | 內容 | 擁有者 | 依賴 | closure？ | 實機時窗 |
|---|---|---|---|---|---|
| **M1** | B3 稽核：`host.server` real／emu 路徑（`realmotion`、`reallive`、real link）有沒有「從速率 0 起 EASE」或其他讓峰值速度低於 `vmax` 的整形；用 emu 量 7–23° 的 move 在 200 deg/s 上限下的峰值，與 √(0.8T)/0.8 模型對照 | Lane A（唯讀，不動凍結分支） | 無，現在做 | 否 | 否 |
| **M2a** | `move --dry` 與 script 的 certify 結果回報每條腿的規劃峰值曲柄 deg/s 與綁住它的限制（rpm／torque／vmax）：在 plan.py 外取樣 `plan.rate(t)` 經 `crank_q` 算（plan.py 在 closure，不改），binder 取 `plan.binding`（Master 12:3x 要求：M3 stamp 前實機移動用 `speed` 比例壓到峰值 ≤ 250，要從規劃本身的輸出檢查） | Lane E | 列車上 main；M2 之前，P1.10 之前 | 否 | 否 |
| **M2** | 離散序列：`move.target` 收列表＋`hold`；整條先認證；`progress` 回報段號；CLI `move --target "x,y,z,r,p,w;…" [--hold S]`；12 §3.3 改列 | Lane E | 列車上 main | 否 | 否（驗收在 M8） |
| **M3** | `vmax`：`plan_move`／`plan_path` 收 `vmax`（budget 的 w_max = min(物理, vmax)）；`move`、`script`、`stream` 同名；刪 `speed` | Lane E（程式）；stamp 由 stamp 擁有者 | SD-motion（與 SD2 同一個 stamp day） | **是**（plan.py） | 否 |
| **M4** | 一個腳本註冊表（含 C1：scripts-motion rebase 到 main，只留它自己的 commit，產生器搬進註冊表）；sim 上跑 wave／brown／chirp | Lane E | 列車上 main；M2 之後（同一批檔，一個寫入者） | 否 | 否 |
| **M5** | B1＋B2 研究：在模型上比較 plan_move vs TOPP-RA、streambudget vs Ruckig（時間、峰值轉矩份額、jerk、plant 追蹤誤差）；先讀文獻與兩套件的官方範例；研究碼放 `design/motion/`，不改 `host/` | 新 session `motion-study` | 無，現在做（plant 追蹤誤差那一欄等 stamp） | 否 | 否 |
| **M6** | 依 M5 判定：採用則把時間律換進 `plan.py`（TOPP-RA）或 `streambudget`（Ruckig）並開 `blend=true`；不採用則把數字寫進本檔、`blend=true` 用 min-jerk 過點的既有作法或維持拒絕 | Lane E（plan.py 部分隨 SD-motion） | M5 判定 | plan.py 是 | 否 |
| **M7** | 驗收工具：C2 的 26 個動作（24 個邊緣來回＋傾斜＋法向序列）做成資料檔＋一支 `host.client` 驅動的驗收腳本，在任何 machine kind 上跑、輸出 max error／delay／峰值速度，對照 felix `~/tmp/sp2/runs` 的 legsd 基準 | Lane E（新檔，現在就能做） | 無 | 否 | 否 |
| **M8** | 驗收：M7 在 emu 上全過（每項 ≤ legsd 基準：max error 2.7°／1.64°、delay ~12 ms）→ real | Lane E 跑 emu（從乾淨、已推的 sha 回報，X18）；Lane A 把 26 個動作寫成 `host.client` 指令交給 Master；**real 由 Master 排時段、執行** | M2、M4、P1.10；M3 若已 stamp 也一起 | — | **是：W-M（約 10 min，驅動上電，26 個動作）**，在 P1.10 之後 |
| **M9** | D（已在帳上）：X43、X47、X47b、序號定址（`real:sn:`）、P0.8 轉圈連續性 | 各自的 lane | 照原計畫 | X47 否 | X47b 與 H 閘在 P1.10 時窗 |

## 3. 順序

現在（stamp 進行中，不碰列車分支）：M1（Lane A 唯讀）∥ M5（motion-study）∥ M7（Lane E，只加新檔）。
列車上 main 後：M2 → M4（Lane E，一個寫入者依序做 verbtable／motion／scripts）。
M5 判定後：M6 的非 closure 部分（Ruckig 若採用）可以馬上做；plan.py 的部分和 M3 一起排進 SD-motion（＋SD2）。
P1.10 之後：M8 的 real 部分（W-M 時窗，Master 排）。

## 4. 要實機時窗的項目（給 Master）

- **P1.10**（已排）：含 X47b 的 rtt 量測、P0.8 的 H 閘（非落地姿態重置不得翻整圈）。
- **W-M**（新）：M8 real 驗收，約 10 min、驅動上電，P1.10 之後、M2／M4 在 emu 驗收全過之後；**Master 排時段並執行**（使用者規則「你負責做實機測試」），Lane A 只準備指令、向 Master 要時段（同 H1）。M3（`vmax`）若那時已 stamp，就在同一個時窗跑 60／250 deg/s 兩檔。
- **每一次上電都要使用者明確同意，由 Master 取得**；agent 不自行上電。
- 其餘（M1–M7）全部在模型、sim、emu 上，不需要時窗。

## 5. 結果

- **M1 ✓（Lane A，12:3x，唯讀）**：`host.server` 路徑沒有任何 EASE 或其他整形（EASE 只在 legsd 的 `host/legs/run.py:24,78`）。`move`：`commands.py:41–52` → `motion.py:66–72` → `plan_path`／`plan_move`。real 的 `realmove.py:40–57` 以 `pose = plan(t)` 執行，不截斷。min-jerk 本身從速度 0 起步，這是 legsd ease 在設計上的對應物，不是缺陷。`budget` 的 w_max＝rpm_cap 2500 RPM／16＝937.5 deg/s（`balance/servo.py:118–121`），從不起作用；host 端唯一更低的曲柄速度限制是 stream 濾波 W＝127.6 deg/s（`streambudget.py:93`，只用在 stream 與中途煞車）。模型上 roll 7／15／23°（speed 1）：T＝0.050／0.095／0.140 s，峰值曲柄 208／229／235 deg/s，全部由轉矩綁住（腿 0／1，τ≈0.4）。峰值隨 delivery 抖動的 chatter 項變約 40%（spread 0 時 298／364／387 deg/s），所以 X2 stamp 之前的數字只是模型值。**結論**：legsd 的 200 deg/s 是 legsd 自己的設定，host 沒有對應的上限；M3 的 `vmax` 250 會成為這些移動實際起作用的限制（現在轉矩剛好讓峰值落在 210–390 deg/s）。emu 量測不另跑，由 M7／M8 的峰值曲柄速度欄涵蓋。
- **M7 ✓（Lane E，main 17f1986d）**：`host/accept.py`＋`host/accept_motions.json`（26 個動作；序列是 Master 那 14 個 legsd arrive 的原樣，θ 經 `th_q` 與 `CrankIK.forward` 換成 pose，附 run 檔名）＋`tools/accept_pin.py`。判定＝max error＋lag：lag 用 `host/tapestat.stat`（legsd 與 real hub 同一個函式），只取行程 ≥ 5° 的腿（X47 修好前避開幾乎不動的腿的偏差；Lane D 的 `delay_legs` 上 main 後改用它）。基準：max error 2.707°／1.637°，lag 13.0／12.73 ms；第一個 0.5° 步的時間（193／131 ms，量的是軌跡的起步）只回報不判定。**lag 的容差（協調者定）**：基準＋2 個 host 取樣週期（量化誤差兩邊各一個；real hub STATUS 800 Hz → +2.5 ms，emu／sim 依其 frame 週期），runner 把用的週期印出來。`th_q` 暫時是本地副本，列車上 main 後改 import。
- **M3 速度掃描（W-A，Lane E，2026-11-29，唯讀分析；不需 stamp）**：資料 `felix ~/tmp/sp2/runs/run-20261129-175754…175854`（24 個有效 run；175829 中止，175842 是 pitch− 200 的重跑，故 175829 與 175842 只取後者）。**窗內只有 150 與 200 deg/s；60 與 250 不在 W-A 裡，M3 的「250 是否綁住」在這批資料上無法判定。** 圖：`docs/unify-plan/fig_m3_wa_speed.png`（來源 `fig_m3_wa_speed.py`）。
  - **定義**（回應 Master 的三點）：① 規劃峰值＝`π·A/dur`（roundtrip 的餘弦峰，取最大腿；與 `host/planpeak.py` 的 min-jerk 峰同一精神，legsd 不是 host 的 Go，故用解析式）；實現峰值＝Savitzky–Golay 一階導數（61 ms，二次），對 800 Hz 網格上的 readback，取運動腿中最大值的 p99，不用 `stat.peak`。指令本身另以 33 點 SG 檢查「是否達到規劃峰」（達到＝≥ 0.95 規劃）。② 誤差＝原始 `max|cmd−read|`（運動腿，travel > 5°）與各運動腿自己的延遲對齊後最大誤差（同 `legerr.py` 的搜尋，0–60 ms、0.5 ms 步）。③ EASE：指令本身沒到規劃峰的 run 標 ×，不進統計。
  - **EASE 旗標**：175756（150，dur 0.171 s，指令峰 82.8＝0.56 規劃）與 175822（200，dur 0.128 s，指令峰 95.2＝0.48）指令本身就沒到規劃峰（短到容不下加速段）；其餘 22 個 run 的指令峰都在 0.98–1.00 規劃（33 點 SG；窄窗 9 點會把 jitter 誤當峰，175842/175852 出現 228–248 的假峰，已排除）。
  - **結果**（達到峰的 11 + 11；median，範圍）：

    | 速度 | 實現 p99 ÷ 規劃 | 實現 p99 (deg/s) | 延遲對齊最大誤差 | 原始最大誤差 |
    |---|---|---|---|---|
    | 150 | 1.051（1.000–1.148） | 157.6 | 0.93（0.77–1.43） | 2.57 |
    | 200 | 1.013（0.985–1.089） | 202.7 | 1.15（0.81–1.70） | 3.27 |

    - 各運動腿自己的延遲 10.5–19.5 ms，中位數約 13.5 ms（與 X47 的「延遲隨腿與 run 變」一致）。
    - `stat.peak` 的尖峰（775.7 yaw+150、328.7 pitch−200、293 x+150、281.9 yaw−200、261.5 y+200）在實現峰裡全部不見（同 run 的實現 p99 分別 159、209、150、218、203 deg/s）。
  - **M3 三問的答案**：
    1. **實現速度跟著規劃走**：150 與 200 都在 ±5% 內（150 的中位數高 5%，與 servo 過衝相符；模型預測的 1.25–1.41× 峰在 legsd 的 roundtrip 上沒有出現）。兩檔之間沒有看得見的折點。
    2. **誤差隨實現峰上升**：延遲對齊後，中位數由 150 的 0.93 到 200 的 1.15（+0.22°，+24%）。線性外推到 250 約 1.37°，這只是外推，不是 250 的證據。原始誤差 2.57 → 3.27（+0.70°），其中大部分是延遲（200 時 13.5 ms × 200 deg/s ≈ 2.7°）。
    3. **250 是否綁住／餘量**：W-A 無法回答。需要 60、150、200、250 各跑（roundtrip，dur ≥ 0.5 s 以免 EASE，每檔 ≥ 3 次重複），在實機時窗跑（felix 目前忙於 stamp，本分析未排隊任何新 run）。
  - **對 M7 驗收閘的含意**：`accept.verdict` 比的是原始 `max_err_deg` 與 legsd 基線 `max_err_deg`（roundtrip 2.707）。W-A 的 200 原始誤差中位數 3.27、最大 4.29，超過 2.707 的 run 數為大多數；但延遲對齊後最大只 1.70。所以 M7 的誤差閘目前是延遲主導，必須改用各運動腿自己的延遲對齊（X47）才有意義；legsd 的 `stat.max`（≤ 2.32）是「以全腿平均延遲平移後的最大誤差」（Lane D 確認：舊規則精確重現既有 pin），即有偏定義，不是逐腿延遲對齊；M7 的閘應改比「逐腿延遲對齊後的最大誤差」對新 pin（Lane D 改寫中：roundtrip 2.707 → 2.497，sequence 1.637 → 0.651）。
- **M3 速度掃描 W-C（Lane E，2026-11-29，唯讀分析；Master 跑，felix `~/tmp/sp2/wc-m3.log`，run 180434…180841，80 個檔、78 個有效）**：6 軸（x+ x− 未跑；x+、y+、z+、roll+、pitch+、yaw+）× 60／150／200／250 deg/s，dur ≥ 0.50 s。圖：`fig_m3_speed_sweep.png`（來源 `fig_m3_speed_sweep.py RUN_DIR LOG OUT_JSON OUT_PNG`，與 W-A 同一套定義）。
  - **排除與旗標**：z+150 #1（180621，真實 host 停頓，raw 7.70，資料無效，排除）；roll+60 #1（180538，link lost，動作資料不完整，排除）。**保留但旗標**：pitch+250 #0（180826）與 roll+250 #1（180838）在 link lost 之前動作資料已完整（末點回到 th0、取樣覆蓋 dur），保留；兩格各另有乾淨重跑（180828、180840），去掉這兩個結果不變。`ownlag` 與 log 的差：raw 完全一致（|Δ| ≤ 0.005），ownlag 我方比 log 低 0.00–0.11（平均 −0.03；差最大的是 pitch+250、yaw+250 的幾個 run）；用的是同一定義（每運動腿自己的最佳延遲，0.5 ms 步），差異來自 Master 的搜尋網格，不影響排序。
  - **結果**（有效 run；median [範圍]）：

    | 速度 | n | 實現 p99 ÷ 規劃 | 延遲對齊最大誤差 (deg) | 原始最大誤差 (deg) |
    |---|---|---|---|---|
    | 60 | 19 | 1.069 [1.033, 1.090] | 0.448 [0.336, 0.588] | 1.206 [1.00, 1.45] |
    | 150 | 19 | 1.045 [1.004, 1.094] | 0.998 [0.762, 1.386] | 2.717 [2.32, 3.20] |
    | 200 | 18 | 1.033 [0.974, 1.090] | 1.142 [0.921, 1.378] | 3.382 [3.01, 3.95] |
    | 250 | 22 | 1.009 [0.957, 1.110] | 1.315 [1.075, 1.707] | 4.136 [3.40, 4.90] |

    - 指令本身到達規劃峰（≥ 0.95）的 run 全部達到，dur ≥ 0.5 s 沒有 EASE 問題。
    - Master 的數字驗證：250 的 ownlag「1.23–1.71」，我方在同一批 log 有記錄的 run 上是 1.18–1.71（log 1.23–1.71，差 ≤ 0.1）；「y+250 raw 4.33、ownlag 1.58」對應 180754，我方 raw 4.33、lag 1.578 ✓。
  - **M3 三問的答案**（只寫資料支持的）：
    1. **實現 vs 規劃**：全部速度的實現 p99 都貼近規劃（中位數 1.01–1.07，最大 1.11）；隨速度降低而偏高（60 的 1.069 可能含編碼器量化與低速的抖動，未驗）。250 的指令峰到達規劃 250（全部 22 個 run），實現也跟著到 250：vmax 在 250 確實是起作用的上限，驅動沒有在 250 掉速。
    2. **誤差隨速度**：延遲對齊最大誤差中位數 0.45 → 1.00 → 1.14 → 1.32（60 → 150 → 200 → 250）。log-log 斜率：60→150 為 0.87，150→200 為 0.48，200→250 為 0.64，即 150 以上增長變緩，但沒有陡峭的折點；在 60–250 的範圍內沒有看到膝點。原始誤差幾乎線性（2.72 → 3.38 → 4.14），主要由延遲決定（約 13 ms × 速度）。
    3. **250 是否綁住／有無餘量**：資料支持的是：在 250 上 vmax 是起作用的限制（指令與實現都到 250），而追蹤誤差仍在平滑增長、沒有膝點；延遲對齊的最大值 1.71 比 Lane D 新 roundtrip pin（2.497）低約 0.8°。**資料不支持的**：250 以上的表現（沒有測，不外推）；以及「250 是驅動的極限」（驅動在 250 仍跟得上）。原始誤差在 150 以上就超過 2.497，所以 M7 的閘必須用延遲對齊，這點與 W-A 結論一致。

## 6. M8：速度上限從第一性原理（Lane E，2026-11-29，只做分析；不動 space/ 與 planner）

使用者方向（經 Master）：「先不要太強硬的預設一些 limit，因為那些是超參數；第一性原理思考為什麼要定義一些標準或上限。」vmax 250 只是我們跑過的最快速度，不是極限。本節回答：**ERR（e 1.5 mm, ρ 150）在真實追蹤下需要多大，以及在某個速度下 e 與局部 slack 的關係。** 圖：`fig_m8_error_budget.png`；資料與程式：`m8/`（`m8_dataset.py` 建每腿資料，`m8_answers.py` 擬合殘差與 Jacobian，`m8_box2.py` 映射到 ERR，`m8_fig.py` 畫圖；資料來源 felix `~/tmp/sp2/runs` 的 W-A、W-C，與 W-B 的單腿 run）。

**6.1 誤差的兩部分（每腿、峰值速度時刻，來自 539 個 leg-run、130 個 run）**

- **延遲（lag）**：每腿自己的最佳延遲 τ 中位數 13.0 ms（IQR 12.0–14.5），在 60–250 deg/s 之間幾乎不隨速度變（13.0、12.5、12.0、12.0）。raw 誤差的中位數 1.78°，其中 **延遲部分 lag·v 佔 73%**。延遲是純時間位移，對 pose 而言是沿路徑的協調位移 τ·ṗ（所有腿同一方向），它是真實的空間偏差，除非主機把指令提前 τ 補償。
- **殘差（lag-aligned，延遲移除後）**：每腿 r = c_v·v + c_A·A，**c_v = 0.00450 [0.00425, 0.00472] deg/(deg/s)**（相當於約 4.5 ms 的等效延遲，成因未驗，候選是伺服 catch-up），**c_A = 0.00401 [0.00328, 0.00492] deg/deg**（A 為該腿的行程）。加速度項在 (v, a) 的擬合中與 v 高度共線（實測 a ≈ 2v²/A，比值中位數 1.04），所以不獨立保留，這裡只用 (v, A)。
  - 10 折（以 run 分群）CV：RMSE 0.124°，p95 |誤差| 0.247°（n = 539）。
  - 外推驗證：只用 v ≤ 200 擬合，測 v > 230（n = 52）：RMSE 0.158°，偏差 −0.024°。
  - 單腿留出：不用 W-B 擬合，測 W-B 的 28 個單腿 run：RMSE 0.125°，偏差 −0.026°。
  - 殘差模型不適用於 v > 250 的外推（沒有資料；不外推）。

**6.2 映射到 ERR 的度量（Jacobian）**

- ERR 度量 = |Δc| + ρ·|Δangle|（mm）。每 1° 單腿曲柄誤差在 home 為 1.50 mm/°，在 104 個 roundtrip 極端配置上中位數 1.50 mm/°（p5 1.09、p95 1.69，最差腿中位數 1.64）。所以一腿 1° 的誤差就產生約 1.5 mm，也就是單腿 1° 幾乎用掉全部 e；Master 說的 0.50–0.72°（2.0–2.9 mm/°）無法重現（見 6.4）。
- 「誤差盒」：每腿在 ±r 內獨立、以 64 個符號組合取最壞角（FK 精確，不線性化）。這是保守上界：六個腿同時以對抗符號達到最壞。
- 三組量（mm，中位數 [p5, p95]，每個 run 的幾何按該速度縮放）：

| v (deg/s) | 延遲（coherent） | 殘差盒 | 未補償總和 | 補償後（殘差盒） | 補償後 ÷ ERR |
|---|---|---|---|---|---|
| 60 | 1.51 [1.31, 2.09] | 1.15 [1.00, 2.11] | 2.66 [2.46, 4.20] | 1.15 | 0.77 |
| 150 | 3.80 [3.26, 5.27] | 2.30 [1.94, 3.91] | 6.06 [5.48, 9.18] | 2.30 | 1.53 |
| 200 | 5.08 [4.35, 7.06] | 2.94 [2.47, 4.91] | 7.88 [7.17, 11.97] | 2.94 | 1.96 |
| 250 | 6.37 [5.44, 8.86] | 3.56 [2.98, 5.92] | 9.74 [8.85, 14.78] | 3.56 | 2.38 |

**6.3 回答三個問題**

1. **真實追蹤需要多大的 ERR**：補償後（主機提前 τ），中位數需要 e ≈ 1.2 / 2.3 / 2.9 / 3.6 mm（60/150/200/250 deg/s）；未補償需要 2.7 / 6.1 / 7.9 / 9.7 mm。e = 1.5 mm 在補償後、中位數下只在約 60 deg/s 以下夠用；未補償時，約 28 deg/s 以上就超出。Master 說「每個速度都超出」不完全對：在 60 deg/s、補償後，中位數（1.15 mm）仍在 1.5 mm 內，只有尾部超出（p95 2.11）。
2. **e 與速度的反向關係**（slack s 是 mm，是下一題的未知量）：盒度量達到 s 的速度，中位數 [p5, p95]：

   | s (mm) | 補償後 | 未補償 |
   |---|---|---|
   | 0.5 | 4.7 [1.0, 12.1] | 1.7 [1.0, 3.2] |
   | 1.0 | 47.0 [4.4, 59.8] | 15.5 [1.6, 16.6] |
   | 1.5 | 89.3 [29.5, 107.6] | 28.5 [10.8, 31.5] |

   這是每個 run 的幾何（A、路徑）在該 pose 上的值，不是 pose 的連續函數；但它說明：速度上限是 slack 與延遲補償的函數，不是常數。
3. **局部 clearance slack**：certificate 沒有可用的連續 slack 數字。`space/collide.py` 的 CLEAR = 1.5 mm 是二元判定（每對零件在 margin 下是否淨空）；`space/error.py` 的 `slack()` 量的是 reach／分支的 joint 擺幅與奇異比值，不是 clearance。缺的東西是：**每個 pose 上，所有對的最小 clearance 扣掉 CLEAR 的餘量（mm）**，由 collide／clearance 匯出。`web/assets/clearance.npz` 只給兩關節的 pair 表（由它可以在部分 pair 上得到 clearance 對曲柄角的函數），而且目前的 stamp 是 stale，不能用於已認證的結果。拿到 slack 後，上表的 s → v 就直接適用。

**6.4 與既有數字的對照（需要 Master 確認）**

- Master 的 errbudget（0.50–0.72°、2.0–2.9 mm/°，pitch+ 最差）在本 checkout 無法重現：同一個 `balance/kin.py`（md5 8ef9a8b5…，felix 與 worktree 相同），但 wc.json 的 pitch+、yaw+、roll+、z+ 姿態在 `CrankIK.solve` 下超出可達範圍（x+、y+ 可解）。在可解的 home、x+、y+ 上，度量為 1.4–1.8 mm/°。需要 Master 的 errbudget 輸出（每個姿態的每腿度量）才能對上。
- 殘差模型的數字來自 W-A、W-C、W-B 的原始 run，與 M7 的 pin 無關；M7 的誤差閘（逐腿延遲對齊後的最大誤差）應與 Lane D 新 pin 比較，此處不改 pin。

**6.5 限制與尚未做的事**

- 殘差盒是最壞角上界，不是機率量；真實誤差的腿間相關性未建模。如果要用機率 ERR，需要量各腿殘差的聯合分佈（現有資料可以做，但未做）。
- 不做 v > 250 的外推（沒有資料）。要知道 250 以上是否還可接受，需要 W-C 延伸到更高速度的 run（窗口規格待 Master 定）。
- 補償（提前 τ）尚未實作；目前主機的延遲是未補償的（上表「未補償」欄是現況）。
- 沒有修改 space/ 或 planner；M3 的 vmax 仍是現有的 250 設定，沒有依此改動。

### 6.6 M8 第二版：目標改為 off-path 誤差（依 Master 的 errslack.py 定義）

第 6.1–6.5 節以「每腿 lag-aligned 殘差」為目標，這個目標是錯的。證書真正需要的是 **off-path 誤差**：對每個 run，兩邊都做 FK（指令與讀回），指令只平移一個共同延遲 d（沿路徑的延遲不算偏離，因為它留在已認證的路徑上），取 ERR 度量 max|Δxyz| + ρ·|Δangle| 的最大值（姿態原點取旋轉中心，與 errslack.py 相同）。

- **量測**（`m8/m8_off.py`，W-A + 有效的 W-C，共 102 個 run）：e_off 中位數 [p5–p95 範圍，最大]：150 → 1.80 [1.33, 3.43]（n 30）；200 → 2.04 [1.59, 3.09]（n 29）；250 → 2.40 [1.80, 5.53]（n 22）。不做共同延遲（raw）時 4.00 / 4.82 / 6.07。
- **差分延遲不是主因**（`m8/m8_perleg.py`）：把每腿各自的延遲 τ_i 補上（而不是共同 d），250 的中位數從 2.40 變成 2.46，沒有下降。每腿延遲的差異在本批資料裡只有 ±1–2 ms（例：z+ 180822 為 13–14 ms；z+ 的 11.6–16.5 ms 我沒有在這批資料裡重現），因此 off-path 誤差主要來自殘差乘上該姿態的 Jacobian，不是延遲差。
- **預測式**（`m8/m8_variants.py`）：e_off ≈ k · box(J(θ_mid), r_i)，r_i = c_v·v_i + c_A·A_i，k = 0.718（全部 run 的幾何平均）。box 是 64 個符號角的最壞值。比較三種變數：殘差+差分延遲（full）、只殘差、只差分延遲。只殘差與 full 幾乎一樣（log-RMSE 0.165 與 0.167）；只差分延遲的比值 3.8、不能用。holdout：只用 v ≤ 200 定 k，測 250，中位數絕對誤差 1.12×。
- **逐軸（250，W-C）**（`m8/m8_axis.py`，圖 `fig_m8_offpath_axes.png`）：x+ 2.20（最大 2.40），y+ 2.38（3.20），z+ 4.08（5.53），pitch+ 2.54（2.70），yaw+ 2.63（3.45），roll+ 2.11（2.16）；本地 slack（Lane E 轉述的 Master 數字）x+ 6.1、y+ 7.7、z+ 6.6、pitch+ 6.5、yaw+ 5.5、roll+ 6.3。**在測到的 250 上，所有軸都在 slack 之內**（z+ 最大 5.53 < 6.6）。
- **模型外推（不是證據）**：k·box = slack 的速度，x+ 431、z+ 412、pitch+ 471、yaw+ 363、roll+ 445 deg/s，y+ 超過 500。這些數來自「殘差對 v 線性」的外推，資料只到 250，不採信。

**對不上的地方（要 Master 確認）**

1. 用同樣的程式（errslack.py 的 best-d 迴圈）對同樣的 run 檔（`runs/run-20261129-180749…180751`，x+ 250）算，我得 2.11 / 2.20 / 2.40；Master 在 `wc-frac.json` 寫的是 3.14 / 3.36 / 3.72，比我高約 1.5 倍，且各軸都有類似的比例。哪個 run 集合或哪個 FK 不同，我看不到。請 Master 給出每個 run 名稱與其 off-path 值。
2. 協調者轉述的「250 的 off-path 2.8–7.7 mm」與「z+ 差分延遲 11.6–16.5 ms」，我在這批 run 上都重現不了（我的 250 範圍 1.80–5.53；z+ 延遲 13–14 ms）。

### 6.7 M8 結論（給 (d) 計畫用）

- 證書的操作誤差需求是 **e_off(v, a, pose)**，量測的定義已在 6.6 固定。目前的資料支持的是：在 60–250 deg/s、所有軸，e_off 的中位數 ≤ 2.5 mm，最大 5.5 mm（z+），都在本地 slack 之內。
- 「vmax 250 是否綁住」：在資料範圍內，**off-path 不是綁住 250 的限制**。能綁住的是：(a) 物理的 rpm_cap（2500 RPM → 937.5 deg/s 的曲柄上限，`balance/servo.py:39`，由 K8 的 1500 RPM 依供電比例推得，這個比例本身是假設，L5 的 24 V 測試才能確認）；(b) 扭矩份額（TORQUE_SHARE，X59）。
- 殘差模型只到 250 deg/s；250 以上的任何數字都是外推。

## 7. (d) 項的計畫（依 17-limits.md；只寫計畫，尚未改程式）

判準：每個 (d) 數值都要換成「由 M8 的 e_off(v, a, pose) ≤ slack(pose)」加上「物理上限（rpm_cap、扭矩）」，導不出來的就刪。closure 狀態來自 `tools/closure-guard.py` 的 closure（159 檔）。

| 列 | 數值與位置 | closure | 導出／替換 | 現在能做？ |
|---|---|---|---|---|
| 1 | `SPEEDS = (60, 250)`，`host/accept.py:26` | out | 刪常數。驗收改在 plan 的峰值上跑，並回報綁住它的限制（binder）；速度掃描的上限不是常數，是 `rpm_cap` 與 M8 的 v*(pose)。 | 是（accept.py 與測試） |
| 2 | `vmax` 250 預設（M3 提案，未進程式） | out（commands）| 不設預設值。`move` 沒有 vmax 時回傳 plan 峰值與綁住它的限制，不回傳 250。 | 是（尚未有程式） |
| 3 | `TORQUE_SHARE = 0.8`，`host/plan.py:45` | **in** | 由扭矩份額導出：servo42d 的轉速–扭矩曲線（`docs/hardware/servo42d-model.md:197`，加速 14.5 W、減速 30.8 W，500 RPM 以上受電壓限制）加上追蹤 deficit 對份額的掃描（0.6–1.0，見 17 的證偽測試）。 | 否：在 emu 上做，依 X59 等 stamp 日；plan.py 在 closure |
| 4 | `OMEGA = 25 rad/s`，`host/setpoint.py:41` | out | 這個數是濾波器的回應速度（使用者要的手感），不是物理量。能導出的只有上界：濾波器的步驟峰值不能超過 room（與 streambudget 的 room 一致）。建議：把使用者可見的單位換成「1% 的沉降時間」（4.7/ω），預設由使用者定，程式不寫死。 | 部分（上界可由 streambudget 算；預設值是使用者的選擇） |
| 5 | `W` 的 0.5（`host/streambudget.py:93`） | out | 0.5 是留給顫振的份額。導出需要量到的顫振扭矩（G474 的電流／扭矩遙測），現有的 run 只有角度，沒有扭矩。不能導出，就以「量到的 p99 顫振份額 + 餘裕」取代，餘裕本身是超參數，要改成由 overrun 的 p99 決定。 | 否：需要遙測時窗（見 6 個時窗規格） |
| 6 | EASE `0.8 s`，`host/crankrig/run.py:22`，`host/legs/run.py:24,78` | out | 17 的導出：t_ease = v_peak / a_max。`a_max` = 0.8 · amax（30250 motor rad/s²，`web/assets/servo.json`）/ N = 86,650 deg/s²；在 250 deg/s 時 t_ease ≈ 2.9 ms，0.8 s 是約 280 倍。改用 plan 的 min-jerk（已有），刪掉 ease 參數。 | 是（程式），驗證要在 emu（等 stamp） |
| 7 | `MIN_TRAVEL_DEG = 5`，`host/accept.py:33` | out | 刪掉。逐腿是否進入 lag 平均由 X47 的 `MIN_PEAK_LEG`（13.7 deg/s，已導出）單獨決定。證偽：找 travel ≥ 5° 但峰值 < 13.7 的 run，看它的逐腿 lag 是否與規則一致。 | 是（accept.py 與 tapestat 的測試） |
| 8 | `MIN_PEAK = 10 deg/s`，`host/tapestat.py:21` | out | 刪掉 run 層級的閘。run 慢＝沒有合格的腿（`delay_legs` 為空）。證偽：比較 run 層級與逐腿閘在 W-B 與 provenance run 上的差異。 | 是（tapestat 與測試） |
| 9 | 物理上限 `RPM_MAX = 2500`（`balance/servo.py:39`）與 `K8_RPM = 1500`、`smooth_rpm` 的供電比例 | **in** | 這是「物理上限」本身，不是超參數，但它的來源是 K8（12–14 V 的 bench 量測）加上「限制隨 V 線性縮放」的假設。要確認，需要 L5（24 V、負載下的 F6 掃描）。在確認之前，上限只能標為假設。 | 否：L5 時窗（Master 排） |

**時窗規格（給 Master，需要真機資料）**

- **T1（扭矩遙測，列 5）**：W-A 形式的 roundtrip，速度 150 與 250，每軸 3 次，同時錄 G474 的電流或扭矩；目的是量顫振份額的 p99。
- **T2（L5，列 9）**：24 V，負載下（列印臂 + 硬幣），F6 掃 500–3000 RPM，再以 F5 acc=0 800 Hz 串流跑同樣轉速；目的是確認 rpm_cap 的供電比例。

**注意**

- 第 3、9 列在 closure 裡；依協調者指示，它們跟 X59 一起等下一個 stamp 日。其他列（1、2、4 上界、6、7、8）不在 closure，可以先做。
- 第 6 列的 0.8 s 不是「被量到的 ease」，它很可能只是歷史值。改成 min-jerk 會改變 legsd 的起步行為，驗證要在 emu 上做，並比較 M7 的 pin。

### 6.8 M8 校正：舊的 CAD rig 讓 §6.1–6.7 的 Jacobian 與 off-path 數字全部錯了（2026-11-29）

**根因**：我的 worktree（train-step6 為底）的 `web/assets/rig.json` 是舊的 CAD 幾何（曲柄 68.8 mm）。felix 的 main 在 2026-11-27 之後改成實機的 108.6 mm 曲柄，並用 `cad/arm.step` 建 arm 零件（commits `b6537199`、`4da8a573`、`1cda97fb`）。felix 的 rig.json（md5 `169b346b…`）與舊的（md5 `2e23ad0f…`）有 361 個差異（曲柄長、關節點、crank_hub 零件）。Master 的 errslack 與 wc.json 的姿態都是在 felix 的 rig 上算的。

**影響範圍**：
- §6.1 的殘差模型（c_v、c_A、τ）來自 run 的資料，與 rig 無關，**仍然成立**。
- §6.2 的 Jacobian（1.5 mm/°）、§6.4 的 box 數字、§6.6 的 e_off（2.40 等）與逐軸表，**全部作廢**，以下是 felix rig 的數字。
- 「CrankIK 解不出 pitch+/yaw+/roll+/z+」的原因就是這個：舊 rig 的可達範圍比 108.6 mm 的實機小。**不是單位或座標慣例的問題**。felix rig 上 wc.json 的六個姿態都解得出來；舊 rig 只解得出 x+、y+。

**① 250 deg/s 的逐 run 比對**（felix rig；e_off = Master 的度量，一個共同延遲，取每個 run 的最小值；pred = 未縮放的最壞角盒 × k，k 由全部 102 個 run 的幾何平均決定，k_full = 0.624；pred_r = 只用殘差的版本，k = 0.728）：

| 軸 | run | v | e_off | pred | pred_r | σ_τ (ms) | 逐腿−共同 (mm) |
|---|---|---|---|---|---|---|---|
| x+ | 180749 | 248.2 | 3.14 | 3.88 | 3.69 | 1.21 | −0.16 |
| x+ | 180750 | 249.4 | 3.36 | 3.79 | 3.70 | 1.28 | +0.48 |
| x+ | 180751 | 248.7 | 3.72 | 4.16 | 3.69 | 1.83 | +0.69 |
| y+ | 180753 | 249.3 | 3.53 | 3.68 | 3.93 | 0.95 | +0.00 |
| y+ | 180754 | 248.8 | 3.72 | 4.02 | 3.92 | 1.37 | −0.23 |
| y+ | 180818 | 249.0 | 3.72 | 4.57 | 3.93 | 0.61 | +0.73 |
| y+ | 180819 | 249.1 | 3.50 | 3.90 | 3.93 | 1.00 | +0.74 |
| y+ | 180820 | 248.6 | 4.85 | 3.56 | 3.92 | 0.34 | −0.17 |
| z+ | 180822 | 248.4 | 7.66 | 6.14 | 6.27 | 0.37 | +0.34 |
| z+ | 180823 | 248.7 | 5.56 | 6.06 | 6.27 | 0.80 | +0.21 |
| z+ | 180824 | 249.1 | 5.67 | 6.20 | 6.28 | 0.84 | −0.56 |
| pitch+ | 180826 | 248.8 | 3.56 | 2.88 | 2.93 | 1.22 | −0.06 |
| pitch+ | 180828 | 249.8 | 3.46 | 3.16 | 2.94 | 0.75 | −0.17 |
| pitch+ | 180829 | 249.4 | 2.79 | 2.73 | 2.94 | 0.55 | −0.12 |
| pitch+ | 180830 | 248.6 | 3.57 | 3.01 | 2.93 | 0.86 | −0.30 |
| yaw+ | 180832 | 249.1 | 5.50 | 4.33 | 4.26 | 1.69 | −0.68 |
| yaw+ | 180833 | 251.1 | 3.69 | 4.11 | 4.29 | 1.60 | −0.03 |
| yaw+ | 180835 | 249.8 | 4.01 | 4.01 | 4.27 | 1.95 | +0.14 |
| roll+ | 180837 | 242.3 | 3.27 | 2.73 | 2.90 | 0.50 | +0.10 |
| roll+ | 180838 | 242.8 | 3.34 | 2.75 | 2.91 | 0.50 | −0.22 |
| roll+ | 180840 | 242.7 | 3.61 | 2.98 | 2.90 | 1.00 | −0.22 |
| roll+ | 180841 | 243.6 | 3.24 | 2.76 | 2.91 | 0.50 | +0.05 |

（完整表：`m8/m8_table250.txt`。）250 的 e_off 中位數 3.59（範圍 2.79–7.66），pred 中位數 3.83（2.73–6.20）。x+、y+ 的 Master 數字（3.14–3.72、3.50–4.85）與 z+（5.56、5.67、7.66）都與我完全一致。

**未縮放的最壞角盒是 e_off 的上界**：在 102 個 run 中，盒／e_off 的比值最小 0.98（1 個 run，200 deg/s）、中位數 1.64、最大 2.28；250 deg/s 的盒中位數 6.14 mm。所以「最壞角」的中位數是 6.1，不是 3.6；3.6 是量到的 e_off 中位數。z+ 180822（7.66）低於它的盒值 9.8。這是經驗上的界，不是嚴格證明。

**② 每腿延遲分散（σ_τ）**：
- 逐腿各自延遲的平移（與共同延遲相比）：250 的中位數 −0.04 mm（變化範圍 −0.68 到 +0.74）。這是「分散被移除後誤差的變化」，中位數接近零。
- 把 σ_τ 放進 log(e_off/pred_r) 的迴歸：斜率 −0.030 每 ms，相關 −0.24（102 個 run）。沒有正向貢獻，所以我沒有加入這一項。
- 結論：在測到的資料上，分散不是 off-path 的主因；但單個 run 可以因分散改變約 0.7 mm（180819、180818），那是尾部，不可忽略地說是零。

**③ CrankIK 解不出的姿態**：見上。felix rig 上六個 wc.json 姿態都可解。我用的是舊 rig，之前的判斷是錯的。

**對 §6.7 結論的修正**：「在測到的 250 上，所有軸都在 slack 之內」不成立。z+ 180822 的 e_off 7.66 高於 Master 給的 z+ slack 6.6。所以 z+ 在 250 deg/s 的 edge 超出 slack。其他軸都在 slack 之內。

**本節提交的程式**：`docs/unify-plan/m8/` 的腳本改由環境變數 `RIG` 讀 rig，預設是舊的 CAD rig。要重現必須設 `RIG=<felix 的 web/assets/rig.json>`。rig.json 是生成物，沒有提交。

### 6.9 判準改為逐點（Master 的第 5 點，2026-11-29）

- **路徑最大值 ≤ 路徑最小 slack 太保守，應改為逐點**：e_off(u) ≤ slack(pose(u))，u 為路徑參數（0 = 起點 home，0.5 = 目標，1 = 回 home）。
- **yaw+ 的例子**：slack 在 FRAC 0.70–0.90 之間是 5.3–5.5 mm，最緊的點在 pose 0 附近（起點，速度 ≈ 0）。250 deg/s 的 run 中，誤差最大值在 u ≈ 0.72–0.80（回程的峰速度點），是 5.50（180832）、3.69、4.01。u < 0.15 的段落誤差 1.4–1.9 mm，對比 pose 0 的 slack 5.3 有 3 mm 以上的餘裕。**所以路徑最大誤差 5.50 對 5.3 會判為不過，逐點判準則通過（只要 u ≈ 0.78 處的 pose 的 slack ≥ 誤差）**。
- **誤差是速度驅動的**：最大值落在峰速度附近（u ≈ 0.25、0.75 的峰，回程較大），不在速度為零的端點。逐點判準下，端點幾乎不會綁住，綁住的是高速段的 slack。
- **實作需要的東西**：slack(pose) 必須對路徑上每個 pose 給出，不只是端點。目前 certificate 只給 ERR 1.5 的二元認證；路徑上每點的 slack 是同一個缺口（見 §6.7 與協調者的 clearance-headroom 設計）。在那之前，逐點判準只能用 Master 的 wc-frac.json（每軸、每 FRAC 的 slack 與 need）作為端點與區間近似。

### 7.1a T1 方案 (a) 的結果（逆動力學）：無法解決 W 的 0.5，改採 (b)

- **做了什麼**（`docs/unify-plan/m8/m8_inv.py`，需 RIG 與 XML，felix 的 rig 與 stewart.xml）：對 250 deg/s 的 11 軸 run（W-C）做逆動力學。θ 取指令（讀回的 SG 導數噪聲太大；讀回版本在模型上無法閉合迴路，見下），q̈、q̇ 以 49 點 SG 導出，τ = M(q)q̈ + h + g（`Dynamics.model`，felix 的模型），馬達加速度 = per_torque·|τ|，份額 = 該值 / a_max（host/plan.py budget）。
- **結果**：平滑部分的份額 **0.09–0.11 of a_max**（250 deg/s，22 個 run，各軸一致）。平滑的運動離加速度上限很遠。
- **為什麼無法定 W 的 0.5**：W 的 0.5 是留給顫振（chatter）的份額。顫振是串流階梯步進，在 tick 以下，θ(t) 看不到。量 θ 只能得到平滑部分。
- **規劃器的綁定限制幾乎全是顫振模型**：把 plan.py 的扭矩綁定（torque binder）拆開（以 4 個 move 為例，T ≈ 0.04–0.07 s）：顫振項佔綁定扭矩需求的 **66–90%**，平滑慣量＋重力只佔 10–34%。也就是說，「扭矩綁定」的 vmax 行為由 chatter = KV·KP·ω·(1/rate + spread)/2 這個**未量測的模型**決定；W 的 0.5 直接影響它。
- **結論**：(a) 無法解決 W 的 0.5。協調者規定「(a) 不能解決才換 (b)／(c)」，這裡符合條件。建議：(b) 0x39 位置誤差作為電流代理（需韌體），或 (c) 外部 24 V 電流表（需硬體）。(a) 的平滑份額仍有用：它說明在 250 deg/s 的 move 上，驅動的加速度不是綁住項，綁住的是顫振模型。
- **不能用 θ 直接逆推顫振**：因為 chatter 是階梯步進，其幅度在 tick 以下；讀回的 SG 導數會把它平均掉。

### 7.2 (a) 的其他注意

- 讀回版本的逆動力學在這個 checkout 上無法閉合迴路（讀回的 FK 鏈在某些 tick 落在 `Dynamics.place` 的分支外），所以用指令版本。這是 X64 的又一個症狀：舊的 `web/assets/stewart.xml`（md5 858aacca）與 felix 的（5d2d690c）不同，必須用 felix 的 XML。
- T2（24 V 下的 L5）：協調者說明 drive 已在 24 V，載重版本在 Master 的步進掃描（300 → 超過 K8 562 deg/s，目標 ~1100），等相機。那時用它的數據。

### 7.1 T1 的規格（方案 (b)：0x39 作為電流代理；韌體變更，合併後才燒錄）

**狀態**：協調者裁定 (b)，不在關鍵路徑上。本節只寫規格。燒錄要等 P1.10 之後、且韌體合併（P0.8 規則：未合併的韌體不在常駐授權內）。在那之前 W 的 0.5 標為 **(d)「未驗證的顫振預留」**。所有數字標註來源：`controller-g474.md` §3（500 kbps、幀長、F5 速率）、§5（排程）、`servo42d-model.md`（0x39 的定義與單位）、`host/wire.py`（線上格式）。

**① 0x39 的輪詢率與匯流排預算**

- 現況：每顆讀取槽 100 Hz，輪替 `0x31, 0x31, 0x3E, 0x31, 0x31, 0x3A`（`controller-g474.md` §5）。韌體沒有用 0x39 做任何決策。
- 幀時間（500 kbps，含 10% 位元填充）：8 位元組回覆 0.244 ms；2 位元組請求 0.139 ms（假設：讀取請求是 2 位元組，依 §3 表的 2 位元組列）。一次讀取 ≈ 0.383 ms 的匯流排時間。F5 每顆 335 Hz（3 tick 送 1）：每顆 335 × 0.244 ≈ 82 ms/s。
- 每條匯流排的既有負載：§3 表的 34.5%（3 顆 F5 + 讀取）。
- 每顆能用的讀取容量：F5 只佔每 3 個 tick 的 1 個，每顆剩約 2/3 × 1 kHz ≈ 533/s；實際上限（留餘量）取 **500 Hz/顆**。800 Hz 不可行（會擠掉 F5 或超過 tick 容量）。
- **生產排程（建議）**：把 0x39 加進輪替為第 7 槽（`0x31,0x31,0x3E,0x31,0x31,0x3A,0x39`），讀取總數不變（100 Hz/顆，每個 0x39 約 14 Hz）；匯流排負載不變（34.5%）。14 Hz 只夠看平均誤差（積分效應），看不到顫振。
- **量測窗（W 的 0.5 用）**：兩條匯流排各挑一顆探針，500 Hz；其他顆 100 Hz。計算：每條匯流排 = F5 24.5%（3 顆）＋ 探針 500 × 0.383 ≈ 19.1%＋其他兩顆 100 × 0.383 × 2 ≈ 7.7% ≈ **51%**（餘量充足）。F5 不變，TEC 風險不變（§3 的 TEC 問題只來自 F5 ≥ 600 Hz/顆）。
- 500 Hz 取樣混疊 800 Hz 的 tick 階梯。振幅要用已知的 tick 相位（TARGET 的時戳）還原；未驗證，要用已知注入的紋波校正（見 ④）。

**② STATUS／HEALTH 欄位**

- **STATUS（0x81，800 Hz，固定長度）不改**：它是連線的活性判定（50 ms 無 STATUS 即斷線），加欄位會改變每個 tick 的負載，且 wire rev 2 的尾端只對 CONFIG 與 HEALTH 有先例。
- **HEALTH（0x83，10 Hz）加尾端，wire rev 3**：每顆六腿各一個窗口的 0x39 摘要（100 ms 窗、每窗約 50 個樣本）：`e_min i16 ×6`、`e_max i16 ×6`、`e_rms u16 ×6`，單位 0x39 計數（51200 計數 = 馬達 360°；曲柄 1° ＝ 2275.6 計數；i16 涵蓋 ±14.4° 曲柄，超過 0x9D 的 23° 馬達門檻 ≈ 1.44° 曲柄）。尾端 36 位元組。`wiremsg.HealthMsg` 加三個 `tuple | None` 欄位；較舊長度解成 `None`（與 rev 2 的做法相同，`MAX_FRAME` = 512 足夠）。
- 紋波的主要指標 = `e_max − e_min`（峰對峰），`e_rms` 是平均。

**③ 代理模型與辨識**

- 驅動器的 P 串級（`servo.json` fit：KV = 389、KP = 450、amax = 30250 motor rad/s²）：驅動器的加速度命令 α_cmd = KV·(KP·e − ω)，e 是 0x39（馬達 rad，實際 − 目標取負號後一致）。所以 0x39 直接是 α_cmd 的代理（小訊號線性，飽和於 amax）。
- **代理的增益不是自由參數**：KV·KP 由擬合給定。要驗證的是擬合在實機上的增益，靠兩個窗口：
  - **靜態**（既有 L1 窗口，`servo42d-model.md` §L1）：Ki = 0，臂水平掛已知重量，逐步降 0x83，記下 0x39 的靜態誤差。靜態剛度 K = η·N²·J0·KV·KP（`host/dynamics.py` `stiffness`）：e 與已知重力扭矩的比值應等於 K⁻¹。這個窗口檢驗 KV·KP 的乘積。
  - **動態**（量測窗，②的 500 Hz 0x39）：用 `excite` 的步階與 W-A/W-C 的 250 deg/s roundtrip。以 0x31 的讀數算出的曲柄加速度（49 點 SG，同 M8 的 `m8_inv.py`）對 KV·(KP·e − ω) 做迴歸：斜率應為 1（單位換算後）；偏離就是增益誤差。
- 代理的準確度界：加速度讀數的噪聲（SG 61 ms）與 0x39 的 500 Hz 混疊；兩者都要報告。

**④ W 的 0.5 的證偽測試**（資料到位後執行）

- 定義：W 的 chatter 份額 s = KV·KP·(e_max − e_min)/2 ÷ a_max（以 motor 加速度計），對應 `plan.py` 的 chatter·ω（模型：KV·KP·N·(1/rate + spread)/2·ω）。
- 證偽條件（任一成立即證偽 0.5）：
  1. 在 W 以內的任一速度，實測 s > 0.5：0.5 太寬，W 必須降。
  2. 在所有速度，實測 s < 0.25：0.5 太保守，W 可以升（但必須以上限表示，不是取代）。
  3. 實測 e 紋波與模型的 chatter·ω 相差 > 30%：模型本身錯（連 0.5 都不用談），chatter 公式要重導。
- 有效性前提：在 emu 上不能做（emu 沒有真實的紋波）；只在實機或 Master 的步進掃描資料上做。噪聲底：F5 關閉、靜止時的 0x39 紋波（量化底線）要先量，低於它的速度不算數。
- 結果寫入 17 的第 6 列；不論結果如何，W 在結果出來前保留為 (d)。

**依賴與順序**：T2（L5 的 24 V 載重資料，Master 的步進掃描）先到；T1 的 (b) 在 P1.10 後實作與燒錄。M8 的逐點判準仍被 headroom 匯出阻擋（Lane C，下一個 stamp 日）。

### 7.2 顫振模型未驗證（d），與 X64 的迴路配對

**（一）顫振模型**

- 規劃器的 chatter 項（chatter·|q̇|，`host/plan.py` budget）在 250 deg/s 用掉 a_max 的 94–98%（current geometry；前面 §7.1 的數字是舊幾何）。依模型，250 deg/s 的停止沒有扭矩餘量。
- **這與 W-C 矛盾**：W-C 的 22 個 250 deg/s roundtrip 每個都在端點減速到靜止，實現／規劃 = 1.01，延遲對齊誤差 1.32°，沒有扭矩耗盡的跡象。依協調者裁定：**模型是錯的或未驗證，不是機器的限制**。
- 因此 `ease_for_path` 在沒有餘量的軸上用 amax，並把 bound 記為 `torque: no room (chatter N% a_max), amax used`；不拒絕啟動。
- 標示：**chatter 模型未驗證（d）**。W 的 0.5（§7.1）同屬 (d)。
- 證偽測試：FW-next 的 0x39 電流代理資料（§7.1 ②、④）。判準：測得的紋波份額 s = KV·KP·(e_max − e_min)/2 ÷ a_max 與模型 chatter·ω/a_max 的比；若在 250 deg/s 的實測 s 明顯低於 94%（例如 < 0.5），模型的 chatter 項就是高估，W 與 pause 的餘量要重算。Lane A 負責 FW-next 的韌體；本節（0x39 的規格）由我擁有，見 §7.1。

**（二）X64：rig 與 stewart.xml 的配對**

- 同一個 build 的配對都閉合，迴路殘差為零：local+local（68.8 mm，舊 build）與 felix+felix（108.6 mm，目前 main）。
- **混合配對不閉合**：felix rig + local stewart.xml 在 pose 0 殘差 1.2 mm／腿，在 home 9.5 mm／腿；local rig + felix xml 在 home 達 12.8–15.4 mm。
- **量到的量**：`stewart.xml` 的 leg tip 站點（`tip0…tip5`，迴路閉合的 weld 站點）位置。local：tip0 = (52.2, 154.5, 169.6) mm；felix：(47.3, 147.6, 174.5) mm。rig 的 `legs[i].crank_len` 為 68.8 vs 108.6。兩者必須同一個 build 才會閉合。
- **不是 felix 的資產問題**：felix 的兩個檔案彼此一致（閉合）。程式碼裡沒有寫死的曲柄常數（已搜尋 host、balance、space、twin、tools、source）；`twin/crank.py` 的註解與 `host/calsign.py:172` 的註解都是記錄，不是常數。
- 風險：兩個檔案可以從不同的 build 被混用（例如只複製其中一個）。stamp 日應檢查每一對的迴路殘差（`Dynamics` 在 home 的閉合），不閉合就拒絕。這是 stamp-day-a 的檢查項，不是目前的錯誤。
- 測試：平台測試改為只用 `SP2_CURRENT_ASSETS`（md5 檢查，felix main 的 169b346b／5d2d690c），沒有就 skip。本地 web/assets 不再被測試讀取。
- **副作用**：§6.9 與 §7.1 之前用本地幾何算的 ease 數字（60 deg/s 1.8 ms、150 deg/s 8.7 ms）作廢；current geometry 上 60 deg/s 為 2.7 ms、250 deg/s 在 home 為 1.1 s、在 heavy 為 3.45 s（bound：torque，附 no-room 說明）。
