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
