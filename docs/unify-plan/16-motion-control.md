# 16. 連續與離散運動控制（協調者，2026-11-29 12:1x）

> 使用者目標（經 Master）：「最終目標是打造好用的連續、離散控制」——經 `host.server`，sim／emu／real 同一組 verb（一個擁有者、verb 表只一張、安全只一處）。本檔把 Master 的分類（A 合約、B 時間律、C 分支與驗收、D 實機鏈路前置）排成步驟 M1–M9、指派 lane、標出要實機時窗的項目。進度記在 00-README §13，偏離記在 [`14-deviations.md`](14-deviations.md)，lane 指派記在 [`15-roster.md`](15-roster.md)。

## 0. 已查到、決定排程的事實

| 事實 | 位置 | 影響 |
|---|---|---|
| `host/plan.py` 在 155 檔簽章 closure 內（`tools/closure-guard.py`，roots `rl/fit.py` 等） | `plan_move`、`budget`、`plan_path` | 改速度上限的語意（M3）或換時間律（M6）**只能在 stamp day**；跟 SD2（X44）、SD10（X53）、胖代理的 fat_ok 證據（X52）綁同一個 stamp day「SD-motion」 |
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
| **M8** | 驗收：M7 在 emu 上全過（每項 ≤ legsd 基準：`host/accept_motions.json` 的 `baseline`，max error 3.601°／0.972°，delay 12.772／12.73 ms；delay 未重現，來源與未重現項見檔內 `origin`）→ real | Lane E 跑 emu（從乾淨、已推的 sha 回報，X18）；Lane A 把 26 個動作寫成 `host.client` 指令交給 Master；**real 由 Master 排時段、執行** | M2、M4、P1.10；M3 若已 stamp 也一起 | — | **是：W-M（約 10 min，驅動上電，26 個動作）**，在 P1.10 之後 |
| **M9** | D（已在帳上）：X43、X47、X47b、序號定址（`real:sn:`）、P0.8 轉圈連續性 | 各自的 lane | 照原計畫 | X47 否 | X47b 與 H 閘在 P1.10 時窗 |

## 3. 順序

現在（stamp 進行中，不碰列車分支）：M1（Lane A 唯讀）∥ M5（motion-study）∥ M7（Lane E，只加新檔）。
列車上 main 後：M2 → M4（Lane E，一個寫入者依序做 verbtable／motion／scripts）。
M5 已判定（不採用，§5）：M6 只剩 StreamFilter 換號煞車（非 closure，Lane E 接在 M2 後）；SD-motion 只帶 M3（＋SD2、SD10）。
P1.10 之後：M8 的 real 部分（W-M 時窗，Master 排）。

## 4. 要實機時窗的項目（給 Master）

- **P1.10**（已排）：含 X47b 的 rtt 量測、P0.8 的 H 閘（非落地姿態重置不得翻整圈）。
- **W-M**（新）：M8 real 驗收，約 10 min、驅動上電，P1.10 之後、M2／M4 在 emu 驗收全過之後；**Master 排時段並執行**（使用者規則「你負責做實機測試」），Lane A 只準備指令、向 Master 要時段（同 H1）。M3（`vmax`）若那時已 stamp，就在同一個時窗跑 60／250 deg/s 兩檔。
- **每一次上電都要使用者明確同意，由 Master 取得**；agent 不自行上電。
- 其餘（M1–M7）全部在模型、sim、emu 上，不需要時窗。

## 5. 結果

- **M1 ✓（Lane A，12:3x，唯讀）**：`host.server` 路徑沒有任何 EASE 或其他整形（EASE 只在 legsd 的 `host/legs/run.py:24,78`）。`move`：`commands.py:41–52` → `motion.py:66–72` → `plan_path`／`plan_move`。real 的 `realmove.py:40–57` 以 `pose = plan(t)` 執行，不截斷。min-jerk 本身從速度 0 起步，這是 legsd ease 在設計上的對應物，不是缺陷。`budget` 的 w_max＝rpm_cap 2500 RPM／16＝937.5 deg/s（`plant/servo.py:118–121`），從不起作用；host 端唯一更低的曲柄速度限制是 stream 濾波 W＝127.6 deg/s（`streambudget.py:93`，只用在 stream 與中途煞車）。模型上 roll 7／15／23°（speed 1）：T＝0.050／0.095／0.140 s，峰值曲柄 208／229／235 deg/s，全部由轉矩綁住（腿 0／1，τ≈0.4）。峰值隨 delivery 抖動的 chatter 項變約 40%（spread 0 時 298／364／387 deg/s），所以 X2 stamp 之前的數字只是模型值。**結論**：legsd 的 200 deg/s 是 legsd 自己的設定，host 沒有對應的上限；M3 的 `vmax` 250 會成為這些移動實際起作用的限制（現在轉矩剛好讓峰值落在 210–390 deg/s）。emu 量測不另跑，由 M7／M8 的峰值曲柄速度欄涵蓋。
- **M7 ✓（Lane E，main 17f1986d）**：`host/accept.py`＋`host/accept_motions.json`（26 個動作；序列是 Master 那 14 個 legsd arrive 的原樣，θ 經 `th_q` 與 `CrankIK.forward` 換成 pose，附 run 檔名）＋`tools/accept_pin.py`。判定＝max error＋lag：lag 用 `host/tapes/tapestat.stat`（legsd 與 real hub 同一個函式），只取行程 ≥ 5° 的腿（X47 修好前避開幾乎不動的腿的偏差；Lane D 的 `delay_legs` 上 main 後改用它）。基準：見 `host/accept_motions.json` 的 `baseline`（現行 max error 3.601°／0.972°；origin 與未重現項見檔）；第一個 0.5° 步的時間（193／131 ms，量的是軌跡的起步）只回報不判定。**lag 的容差（協調者定）**：基準＋2 個 host 取樣週期（量化誤差兩邊各一個；real hub STATUS 800 Hz → +2.5 ms，emu／sim 依其 frame 週期），runner 把用的週期印出來。`th_q` 暫時是本地副本，列車上 main 後改 import。
- **M5 ✓（Lane C，`design/motion/`，main 1128032c）：沒有候選過決定 4，M6 不採用任何新規劃器。** TOPP-RA：激發齒輪箱、超出預算（功率上限沒進約束）；S-curve：激發齒輪箱；Ruckig 平滑 stream：違反上限。**M6 的形狀（協調者定）**：`plan_move`／`plan_path` 維持 min-jerk；時間最佳化只在加了轉矩變化率上限、且功率改成隨速度變的轉矩上限之後才重評；blend 需要轉角圓化，不用直接拼接。`StreamFilter` 保留，加「換號煞車」修 0.4 % 的反向過衝（`host/streambudget.py`，不在 closure；Lane E 列車上 main 後、跟 M2 同一個寫入者）。所以 SD-motion 只帶 M3（`vmax`），沒有 M6 的 plan.py 改動。
- **M3 證據（18:0x，Master 修正 W-A）**：legsd 的 EASE 從靜止起步要 0.8 s（X41），短程移動到不了設定的峰值。arrive 模式實測峰值 ≈ √(peak·far·π/1.6)，10° 的移動設 150／200／250 只到 54／63／70 deg/s。所以 W-A 改用 12 個認證邊緣姿態（far 39–72°）在 150／200 來回，加上既有的 60／250 共 4 檔；只有 far ≥ 0.8·peak/π 的姿態（例如 yaw± 72°）才真的跑到設定值。**這些都是 legsd（有 EASE），real 路徑（host.server 沒有 EASE，M1）對 vmax 的關鍵證據仍是 W-M。**
