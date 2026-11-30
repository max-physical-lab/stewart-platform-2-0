# 10 風險、硬體安全、驗證、切換與待使用者決定（P0 到 P5 總收斂）

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：§6 移到 09 §A；§8 的順序已由 00-README §7 更新；§11 新增 U15、U16；「影子放子行程」的理由已更正為 GIL／CPU（00-R24）；10-C2 是 `cal.*` schema 的唯一裁決（00-R2）。引用一律加前綴：`10-C<n>`、`10-X<n>`。

> 本檔是統一計畫（`docs/unify-plan/02` 到 `08`）的收尾：把「怎麼證明沒壞」「怎麼不傷到機器」「怎麼切到 felix」「壞了怎麼退」「先後順序」與「只有你能決定的事」寫成可直接執行的規格。
> 本步驟為程式碼唯讀：repo 內只新增本檔；felix 只跑唯讀指令；沒有跑測試、建置、伺服器，沒有動 git 狀態，沒有碰序列埠。
> 證據標記：`path:line` 是本次親自讀到的現況；`felix:<指令>` 是本次在 felix 實跑的唯讀指令；`[設計 0X §…]` 是引用工作流設計文件（該物件今天還不存在，要靠該步驟建立）。

---

## 0. 怎麼讀這份文件

| 你想知道 | 看哪裡 |
|---|---|
| 現在到底是什麼狀態（已驗證事實） | §1 |
| 哪些事會出事、誰負責擋 | §2 風險表、§9 資料遷移風險 |
| 動真機前的所有關卡 | §3 硬體安全閘 |
| felix 擁有者怎麼切 | §4 切換 runbook |
| 退回去怎麼退 | §5 每階段回滾 |
| 怎麼證明「重構沒改行為」「模擬跟真機一致」 | §6 驗證策略 |
| 各工作串互相打架的地方怎麼裁決 | §7 衝突裁決 |
| 先做什麼、哪些可平行 | §8 時程與順序 |
| 本檔自己負責建立的步驟（含測試與驗收） | §10 步驟卡 |
| 只能你決定的事 | §11 待使用者決定 |

---

## 1. 已驗證事實（本次親自查證）

| # | 事實 | 證據 |
|---|---|---|
| V1 | 合併閘依序跑 `ruff`、`tsc`、`basedpyright`（只查變動檔）、`closure-guard`。檔頭仍寫「~155 files」，設計用 `closure()` 實測是 159 檔。 | `tools/lint.sh:6-19`；[設計 03 F14、04 §1] |
| V2 | `test:changed` 跑全部 node 測試，加上距離 ≤1 的 pytest 檔，預設層級 `-m 'not slow'`。沒有全套測試。 | `tools/test-changed.sh:2-8`；`pyproject.toml:43` |
| V3 | 三個 marker：`slow` 只有全套才跑；`golden` 依平台，缺 golden 就失敗、不 skip；`timing` 只認 oscar 的時鐘。 | `pyproject.toml:44-47` |
| V4 | `tools/run.sh` 從 oscar 起預設送 felix、在 felix 排隊、不回 oscar；dirty tree 以快照 commit 送過去；**呼叫者的環境變數不轉送**（要用 `env FOO=1 cmd`）。 | `tools/run.sh:5-7`、`tools/run.sh:13-16` |
| V5 | 軌跡雜湊工具 `vision.simhash` 只涵蓋 Balance；`host.perfab` 比兩個 checkout 的每 session 結尾 digest；`space.wallab` 管動作空間判定雜湊。 | `vision/simhash.py:1-7`；`host/perfab.py:1-13`；`CLAUDE.md`「計時」一條 |
| V6 | 「真機路徑不載入 mujoco/coal」守衛只涵蓋 4 個模組。 | `tests/test_real_no_sim_imports.py:10` |
| V7 | 硬體鐵則（1.0 血淚）：42D 進 bus-off 只能斷 24V 再上電；馬達 power-cycle 後控制器必須重開機；高傾角絕不斷電（1.0 在 pitch 23° 斷電，從 z140 摔到 z75）；流程是 home、降落位、斷電；燒錄韌體前一定先降落。 | `docs/hardware/lessons-from-1.0.md:12-13`、`:52-53` |
| V8 | bring-up 規則：首批動作 ±2° 曲柄、1 s、手放在電源上；順序 `status`、`enable`、`hold`、`stop`、`enable`；傾角超過 5° 拒絕 release；CONFIG 只在 `off|booting` 狀態被接受（其他狀態韌體回 ok=0，因為驅動器通電時改映射會讓曲柄擺 22.5°）。 | `docs/bringup.md:16-18`、`:127`、`:147` |
| V9 | **felix 現況（2026-11-28 實測）**：legs daemon pid 18708（`z-wt`，已跑 11 h 35 m）獨占 `/dev/cu.usbmodem11301`（`lsof` 只列出它）；camd 94302（`board-wt`）、camsrv 65180（main venv）、skiplanding 93979 在跑；`com.stewart2.twin` pid 52436、last exit 1；一條 stamp-day `stages.py run assets` lane（pid 42291，路徑 `sp2-run-3ba6e417…`）已跑 1 h 35 m；`status.txt`：`state=fault`、`drives=off×6`、六條腿都是「no reply 3× 150 ms」。 | `felix:ps -axo pid,etime,command`；`felix:launchctl list`；`felix:cat ~/tmp/sp2/ctl/status.txt`；`felix:lsof /dev/cu.usbmodem11301` |
| V10 | `com.butler.stewart`（1.0）不在 felix 的 `launchctl list`，沒載入。 | `felix:launchctl list` |
| V11 | emu 測試骨架已存在：`tests/realws.py:51 emu_server(booted=…)`，以及 `test_real_safety.py`、`test_link_*`、`test_g474c_*`（C 核 co-sim）。 | `tests/realws.py:51`；`ls tests` |
| V12 | **felix 的 `z-wt` 版 daemon 沒有訊號處理**（grep `SIGTERM|Terminated|signal` 為空）；main 的 daemon 有 `terminating()`（SIGTERM/SIGHUP 轉為例外、先停機再關 session）。所以對 felix 現行 daemon 只能用 `lg quit` 或 `kill -INT`，不能用普通 SIGTERM。 | `felix:cd ~/tmp/sp2/z-wt && grep -n "SIGTERM\|Terminated\|signal" host/legs/daemon.py`（空）；`host/legs/daemon.py:76,191,205` |
| V13 | `lg quit` 是以 `cmd` 檔傳指令、1.5 s 後用 `pgrep` 確認；`lg start` 預設從 `z-wt` 啟 repo 的 daemon，`SP2_CALIBRATION` 指向 `~/tmp/sp2/calibration.current.json`。 | `felix:cat ~/tmp/sp2/bin/lg` |
| V14 | `~/sp2-state` 在 felix 尚不存在；`~/tmp/sp2/calibrations/` 有 15 份快照、另有 2 份 `calibration.pre-*`（合計 17，與設計一致）；`~/tmp/sp2/runs/` 有 266 個項目。 | `felix:ls ~/sp2-state`（No such file）；`felix:ls ~/tmp/sp2/calibrations \| wc -l` |
| V15 | `calib.save` 只寫 7 個 key（version、legmap、sign、turns、zero、current_ma、meta），這是「寫回會丟其他段落」的來源；寫檔本體用 tmp 檔加 fsync 加 `os.replace`（原子，但沒有鎖、沒有 rev、沒有歷史）。 | `host/cal/calib.py:81-83`、`:162-177` |
| V16 | 動詞白名單目前有兩份手抄：`ACTIONS` 在 `realcmd.py:18` 與 `wiremsg.py:22`，內容相同。 | `host/served/realcmd.py:18`；`host/link/wiremsg.py:22` |
| V17 | 300 行貼線的檔：`web/control/main.js` 300、`host/live.py` 300、`host/served/reallive.py` 288、`host/served/realsession.py` 269。`tests/test_repo_rules.py:23` 的 `OVER` 是空字典，意思是任何超線都是新違規。 | `wc -l`；`tests/test_repo_rules.py:23` |
| V18 | `cad/hardware.json:2` 寫 `crank_len: 108.6`；CLAUDE.md 的 68.8 mm 是舊值。 | `cad/hardware.json:2` |
| V19 | `host/cal/calstore.py`、`host/safety/powerrules.py`、`host/verbs.py`、`deploy/` 今天都不存在（`ls` 回 No such file）；本計畫所有步驟皆從零建立。 | `ls host/cal/calstore.py host/safety/powerrules.py host/verbs.py deploy` |

**推論（未驗證，標記為假設）**：V9 顯示六條腿都沒回應且 `drives=off`，驅動器的 24 V 很可能是關的。若是，依 V7，切換後第一次上電的順序必須是：你打開 24 V，**然後**在 G474 為 `off` 時 reset 或重送 CONFIG，之後才允許 Enable（見 §3 H1a）。切換 runbook 的第 3 步會要求你現場確認。

---

## 2. 風險表

可能性：低／中／高。衝擊：低／中／高／危害（可能傷到機器或人）。「負責步驟」是該風險的緩解被實作的位置。

| ID | 風險 | 可能性 | 衝擊 | 緩解 | 負責步驟 |
|---|---|---|---|---|---|
| R01 | 舊程式（pre-P0 的 `calib.save`）在 felix 覆寫校準檔，丟掉非 host 段落（V15） | 中 | 高 | H0 禁令：P1.10 前不准在 felix 跑 `ident.bringup --real` 與 `calcli` 寫入；P0.1 加 `ForeignWrite` 偵測（外來寫入必須先 `calcli adopt`）；歷史快照 rev 0 存逐位元原檔 | P0.1、P0.7、§3 H0 |
| R02 | felix 的 `calibration.current.json` 裡 `meta.measured` 是布林，`calfile._measured` 會 raise（`ident/calfile.py:177` 一帶） | 中 | 中 | 匯入時正規化；新增 `test_measured_bool_normalised` | P0.2 |
| R03 | 切換時 G474 處於未知狀態（V9：fault、無回應），第一次上電順序錯誤 | 中 | 危害 | §3 H1a：24 V 與 reset 的順序、`status` 六顆有限讀值且 `link.bad = 0` 才進 Enable；你全程手放電源上 | P1.10 |
| R04 | 兩個擁有者同時開序列埠（舊 daemon pid 18708 與新 hub） | 中 | 高 | 切換先 `lg quit` 且 `lsof` 為空才啟動新服務；P1.9 `serial.owner` 讓搶埠錯誤指名擁有者；埠本身獨占開啟（`docs/bringup.md:147`） | P1.9、P1.10 |
| R05 | 對 felix 現行 daemon 用普通 SIGTERM，驅動器沒被停就死（V12） | 中 | 高 | runbook 只准 `lg quit`，退路 `kill -INT 18708`；已驗證 z-wt 無訊號處理 | §4 步驟 5 |
| R06 | 高傾角斷電或 release（1.0 實砸，V7） | 低 | 危害 | `powerrules` 的 release 守衛：不在 pose 0（0.5° 內）拒絕，`--force` 僅人類頁面兩段確認；`watchdog` 永遠不下 Release | P1.1 |
| R07 | CONFIG 被送進「booting 但驅動器已 ON」的 G474（Q2；V8 規定只在 off/booting 接受） | 低 | 危害 | **先寫重現測試**（`test_link_hostsafety.py`），若失敗即為安全缺口，立刻回報你並在 P1.1 修；規則複製自韌體模型並由 `test_state_sets_match_the_python_firmware_model` 釘住 | P1.1 |
| R08 | Stop 被租約擋住或排隊 | 低 | 危害 | P1.3：`power stop` 與 `stopScript` 人人可用、不先 claim；加 DV6 測試「certify 中按 Stop 會作廢啟動」 | P1.3 |
| R09 | 使用者頁面與 agent 搶租約，雙方都被拒（今天 playground 完全沒送 claim，頁面第一個指令必被拒，見 [設計 02 摘要]） | 高（現況） | 中 | P1.3：`leads` 接受 `holder in (None, page)`；GUI 搶租約需兩段確認（U2）；`hello.leaseRenewS` 統一續約週期 | P1.3、P1.6 |
| R10 | hwc schema `hwc/1` 凍結：hello/frame 加欄位被拒或破壞舊頁 | 中 | 中 | 只加不改；C3 裁決：readiness 放 top-level `hello.readiness`，`modes[]` 維持 `{name,label}`（hwc 型別是 `Mapping[str,str]`）；任何 hwc 改動先在 `hw-console` 合併、再升 pin | P1.4、P1.5 |
| R11 | 動到 159 檔簽章 closure（`fwpower`、`machine`、`runner`、`modes`、`plan`、`host`、`hostfk`、`level` 在內）導致 155 檔簽章失效 | 中 | 高 | 每個 commit 的 T0 要求 closure-guard 報 0 檔；sim 與 real 電源規則對等用新模組 `powerrules` 達成，不改 `fwpower`；P4.5 把 `lint.sh` 的 ~155 改成動態計數 | 全部；P4.5 |
| R12 | 熱點檔多人修改衝突：`reallive.py`、`realcmd.py`、`verbs.py`、`realsession.py` | 高 | 中 | §8.3 單一擁有者順序；C9：P1.7 一次完成 `reallive` 拆檔；每條 lane 自己的 worktree，從 origin/main 切；提交用 `git commit --only -- <paths>`（memory `shared-checkout-commit`） | §8.3 |
| R13 | 300 行上限：`main.js`、`live.py` 已貼線（V17） | 高 | 低 | P1.6 先把 `main.js` 降到 ≤280 再加東西；P1.3 在 `live.py` 加 1 行時，P5.1 淨增 ≤0 | P1.6、P5.1 |
| R14 | felix 記憶體不足或與 stamp lane 搶資源（V9 的 assets lane 還在跑） | 高（現況） | 中 | 等該 lane 綠燈結束再開別的建置；每個 EA 套件的 `-m` 用 `/usr/bin/time -l` 量到的 RSS，不猜；lane 看門狗會 SIGSTOP 最新工作（pitfall `lane-underdeclared`） | A4、§8 |
| R15 | emu 全綠、真機行為不同 | 中 | 高 | 保真度檢查 FD-1 到 FD-9（09 §A5）；emu 證據與真機證據分檔，emu 永遠不能開真機階段；H-gate 才是真機驗收 | §6、§3 |
| R16 | 影子孿生拖慢 tick（真機 200 Hz 迴圈、G474 靜默 250 ms 即停） | 中 | 高 | 影子在子行程；tap 只抄線上位元組；P2.6 tick lateness 超標自動暫停；驗收：開影子 tick p99 增幅 ≤10%、只開 tap ≤2%；隨時 `shadow off`（不需重啟） | P2.4、P2.6、H-P2 |
| R17 | 影子誤報 drift：C 韌體 F5 速度是 3000 RPM、Python 鏡像是 2500（`firmware/g474/core/fw_cfg.h:116`），`FW_SLEW` 未建模 | 高 | 中 | 門檻 = 3 × emu 零誤差 floor 的 p95；FD-4：floor 必須可分（crude 殘差 ≥ 2× 門檻），不可分就回報你、不調參；缺 floor 資產時測試失敗 | P2.4c、P2.9 |
| R18 | camd 在 launchd 下拿不到相機 TCC 權限 | 中 | 中 | U6：先試 app bundle，失敗退回 Terminal 登入項目；舊 `camd.command` 保留到 P4.5 | P3.10 |
| R19 | 單張照片的落地判斷誤把校準 zero 改壞 | 中 | 高 | 單張照片永遠不寫入；`skipmonitor` 需第二張一致照片；自動套用預設 off（U-P3-4） | P3.7 |
| R20 | 視覺基準站在「3 重對稱 twin」上（yaw −120.4°、lens rms 0.69 px）導致零點提案錯 | 中 | 高 | 匯入時標 `stale`、`twin_suspect`，僅供報告、零套用；重新校準需 H-P3-board | P3.3、P3.10 |
| R21 | 相機與板錄製在 P1.10 到 P3.6 之間不可用（C5） | 高（已決定） | 低 | U14：接受空窗；`boardrun go` 與 `skipwatch check` 凍結不移植；skip watch 今天本來就只報告 | P1.8 |
| R22 | 資料遷移遺失或損毀（163 份 tape、102 份 link、約 2.0 G） | 低 | 高 | 來源只複製不搬動；APFS clone 加 sha256；`tape/0` 只在讀取端正規化；剩餘空間 <2× 就拒絕開始；先封存 tar 加 `.sha256` 到冷藏碟；U9 之前不刪原檔 | P4.4 |
| R23 | `runs/index.json` 有兩個寫入者（8730 與 8731）發生 tmp 檔名競爭 | 中 | 中 | hw-console P4.3a（每 pid 獨立 tmp 檔名）必須在 `com.stewart2.real` 開始寫 runs **之前**合併並升 pin | P4.3a（M0） |
| R24 | 部署閘被繞過或誤擋：驅動器開著時重啟 `real` | 低 | 危害 | `deploy-felix.sh real` 先讀 `/api/deploy`，只有 off、或 fault 且全部驅動器 off 才放行；只有你能打 `--force-human`；`test_deploy_scripts` 靜態檢查 gate 呼叫在每個 `kickstart` 之前 | P4.2b |
| R25 | `com.stewart2.twin` 換成 `com.stewart2.sim` 時 8730 埠競爭，約 30 s 無服務 | 中 | 低 | 先 `bootout` 再 `bootstrap`；舊 plist 保留在 `~/sp2-state/legacy/`，回滾即 `bootstrap` 舊 plist | P4.2c |
| R26 | MANIFEST `services` 與實況不一致，`pcheck` 轉紅 | 中 | 低 | butler 編輯、`bpush`、`pcheck` 在同一個視窗內做完（`~/butler`，只在 oscar 改） | P4.2c |
| R27 | 曲柄長度 68.8 與 108.6 不一致（CLAUDE.md 過時；oscar 的 `web/assets/rig.json` 仍是 68.8，[設計 03 F18]） | 中 | 高 | P0.6 `check_geom`：校準檔印的 crank 與 rig 不合就拒絕；U4 重匯 STEP 前以 `cad/hardware.json:2` 為準 | P0.6 |
| R28 | sign-off 閘誤擋合法的舊平面檔，或放行未實測的 sign | 中 | 高 | 舊檔帶 `legacy_signed` 警告仍可開；非舊檔必須 `leg_map.confirmed` 且雜湊吻合；誰能 sign-off 是 U3 | P0.4、P3.5 |
| R29 | rezero 中途崩潰，journal 掛著 `pending` 使機器拒絕 enable | 低 | 中 | 開機時 `reconcile` 四種 CRC 分支 + `hold_enable`；**不在實機上注入故障**，只用 emu 證據 | P0.3 |
| R30 | 隱藏分頁租約過期後被 agent 取走時機不對 | 中 | 中 | 驗收「分頁隱藏後 ≤6 s 內 agent 可接管」；只在分頁可見時續約 | P1.3、P1.6 |
| R31 | emu 的證據被誤當成真機證據開啟 S1 到 S5 | 低 | 危害 | 分檔 `ladder.emu.json` 與 `ladder.json`；`test_ladder` 斷言 emu 證據永遠打不開真實階段；升階需你調高 `--stage-max` | P5.3 |
| R32 | agent 在你不在場時操作真機 | 低 | 危害 | §3 標準規則 2：每個 session 都要你在聊天裡同意；`power stop` 永遠允許；組織規則「agent 不碰實機」 | §3 |
| R33 | `calstore.update` 在 200 Hz 迴圈間隔內太慢，使 G474 因 250 ms 無資料而停 | 低 | 高 | 在 felix 量 p99 ≤ 40 ms 才算過；寫入放在 tick 之間 | P0.1 |
| R34 | 熱路徑新增模組意外載入 mujoco | 中 | 中 | C10：模組只在「已通過」的同一個 commit 才加進 `MODULES`；P4.3d、`hostframe` 瘦身提前到 P1.8 | P1.8 |
| R36 | 轉圈連續性假設「斷電期間機構移動 < 半圈（11.25° 曲柄）」：G474 reboot 以 `q_ref` 選整圈（`fw_q_forget`）、host 以 last_q 比對（P0.8）；平台斷電落下超過半圈會選錯整圈 | 低 | 高 | P0.8 連續性檢查設 `hold_enable`、只經 rezero(keep_fraction)／`calrun.zero.apply` 修正；P3 視覺 still 當裁判（第二張一致＋整齒）；韌體須在 landing 姿態燒錄（使用者） | P0.8、P3.7 |
| R37 | felix 上的重運算拖慢 legs daemon（實測 `loop_ms_max` 718 ms、`link lost: Write timeout`）→ G474 250 ms 靜默 fault | 中 | 高 | 驅動器 on 時不在 felix 起重工作（`tools/run.sh` 送 felix 前先讀 owner 狀態）；P1 以後 owner 行程 nice −5／QoS user-interactive，lane 工作 nice 10 | P1.10、P4.2 |
| R38 | 驅動器供電短暫中斷（< ~0.45 s）時驅動器重啟但不觸發 no-reply fault，0x31 歸零後 q 悄悄變成上次 0x92 的姿態（turn-continuity review 剩餘缺口） | 中 | 高 | 韌體加 0x31 跳變／重啟特徵檢查（give-up 後第一個回覆或超過物理可能步長即視為重啟，以 q_pre 執行 fw_q_forget），C 測試含突變驗證；在 P1.10 燒錄前合併。已實作 `r38-restart-wip` ff0a525b：任何狀態跳變界 `FW_JUMP_MARGIN`(2×)·`FW_SLEW`·max(Δt, tick)+`FW_JUMP_TOL`(0.5°)、OFF 另判靜止漂移、持握中 0x3A=0 且非 0x3E 跳脫 → 忘角＋fault；Python 端隨 SD9。**P1.10 前 bench 必量**：0x31 讀值雜訊與 ON 下實際最大轉速／超越量，回填 TOL 與 MARGIN（現為猜值） | P1.10 前 |
| R35 | 純文字文件與現實漂移（CLAUDE.md 說「twin 停著」、實際是 felix 在跑） | 高（現況） | 低 | P4.6 重寫；`test_entrypoints.py` 比對註冊表與 `deploy/endpoints.json` | P4.5、P4.6 |

---

## 3. 硬體安全閘

### 3.1 標準規則（每一道閘都適用）

1. 你人在現場，手放在電源開關上（`docs/bringup.md:18`）。
2. agent 沒有你在聊天中對「該 session」的同意，絕不 Enable、移動、強制 release，也不點 TCC 對話框。`power stop` 永遠允許。
3. 斷電順序是 home、降落位、再斷電，**不在傾斜時斷電**（`docs/hardware/lessons-from-1.0.md:52`）。Release 不限姿態（使用者 2026-11-28 保證摩擦 hold 住，master 2026-11-29 於 θ80 實測）；只有 `tilted`／`pose_unknown`／`qok_bad`／`reads_*` 會擋，由人類在 GUI 打勾 `--force` 並確認手扶著平板才覆蓋。
4. 燒錄韌體前先降落（`docs/hardware/lessons-from-1.0.md:53`）。
5. bus-off 或某顆驅動器沉默：先斷 24 V 再上電，然後在 G474 為 `off` 時 reset 或重送 CONFIG（`lessons-from-1.0.md:12-13`；`docs/bringup.md:127`）。
6. 部署閘：`/api/deploy` 回報 off、或 fault 且全部驅動器 off，才允許 `deploy-felix.sh real`；`--force-human` 只有你能打 [設計 07 §6]。
7. `--stage-max` 是模式天花板，只能由你口頭調高 [設計 08 D12]。
8. 首批動作永遠小：曲柄 ±2° 在 1 s 內（`docs/bringup.md:18`）。

### 3.2 閘表

| 閘 | 步驟 | 先決條件 | 你做什麼 | 通過標準（可量測） | 中止與回滾 |
|---|---|---|---|---|---|
| H0 | P1.10 之前一直有效 | 無 | 無 | felix 現行校準檔不被新程式碼寫入；pid 18708 仍跑 pre-P0 `calib.save`（V15），此期間禁止 `ident.bringup --real` 與任何 `calcli` 寫入 | 無 |
| H1 | P1.10 擁有者切換 | EA-RC 綠；V9 的 assets lane 已結束；U1、U13 已回答 | 確認 rig 與平板在 pose 0 或在支撐塊上；手放電源 | `lg quit` 後 5 s 內 `lsof /dev/cu.usbmodem11301` 為空；`host.client --hub real hello` 顯示 kind=real、power=off、rig 正確、`calibration.legacy`；`serial.owner` 指名 `com.stewart2.real` | `launchctl bootout gui/$(id -u)/com.stewart2.real`；`lsof` 為空；`nohup ~/tmp/sp2/bin/lg start`（`z-wt` 保留 7 天） |
| H1a | 新增：24 V 上電 | H1 通過 | 打開驅動器 24 V | `status` 顯示六顆有限讀值、`link.bad = 0`；`power clear` 或 reset 後 G474 為 `off`（不是 `fault`） | 關 24 V |
| H1b | 新增（X35／SD10，fc4f910c）：驅動器 OFF 時的暖機停頓 | H1a | 驅動器 24 V 開、未 Enable | 觸發 plant 暖機（重啟擁有者或 `warm`），整段期間 `link.bad = 0`、G474 無 USB 故障、狀態維持 `off`；記下最大 STATUS 間隔（emu 為 166 ms，主機停頓 185–219 ms），確認實機 USB/CDC 也會把停頓期間的資料堆在緩衝裡（PC 看門狗 LINK_TIMEOUT 50 ms 靠這個行為；交接期間預算放寬到 0.5 s） | 關 24 V；若有連線故障則暖機改為只在 24 V 關閉時進行 |
| H2 | 第一次 Enable | H1a | 在 playground 按 Enable | 6 s 內到 `on`；無 `jump` 故障（跳變守衛 2° 與 3°） | `power stop` |
| H3 | 第一次 Release | H2；在 pose 0 | 兩段式 Release | 到 `off` | 不適用 |
| H4 | 第一次動作 | H3 | 在場觀看 | 平台 rig：Z +2 mm、速度 0.2；crank-level rig：`legs move all θ+1 --peak 3`。到位，追蹤誤差 <4° | Stop |
| H5 | 第一次 agent 指令 | H4；你在聊天中同意 | 觀看 | 同一個動作經 `host.client` 得到同樣結果 | Stop |
| H6 | 強制 release | 無 | 只有人類、GUI 勾選框 | 有紀錄 | 不適用 |
| H-P0-2 | 第一次 store rezero | H2 到 H5 完成 | 無 | 「保留比例不變」的空 rezero：`turns` 不變、rev +2、讀值差 <0.05°、非 host 的 key 逐位元相同 | `calcli restore` |
| H-P0-3 | 第一次 store trim | 機器 on，單腿 | 無 | +0.5° 然後 −0.5°；zero 回到起點，誤差 <1e-12 | `calcli restore` |
| — | rollback / reconcile | — | — | **永遠不在實機上注入故障**，只留 emu 證據 [設計 03 H4] | 不適用 |
| H-P3-TCC | camd 在 launchd 下 | P3.1 到 P3.9 已部署 | 透過 Screen Sharing 授權相機一次（U6） | `/api/camera/status` 在 `kickstart -k` 後約 30 fps | 退回 `--terminal` 與舊 `camd.command` |
| H-P3-skip | skip watch | 匯入完成 | 無 | `skip-watch on`、apply **off**（twin 模型）；每次落地一列且有 `decision` | 關閉 |
| H-P3-board | 重新建立基準（U-P3-3） | 驅動器 on；板在釘上 | 手持鏡頭板；板錄製只在 pose 0 釋放 | lens rms ≤0.3 px；提案 sd ≤0.1°；非 twin | `cal restore`（機器 off） |
| H-P3-zero | 第一次 board zero 套用（U-P3-5） | 上一條通過 | 檢視後自己按 Apply | 每條腿的讀值與真值差 ≤1°（`rezero.TOLERANCE`） | `cal restore` |
| H-P2 | 影子在真機（P2.9） | platform rig，或已做 P2.8；EA-P2 綠 | 開啟、跑 `excite` 於 0.25 | tick p99 增幅 ≤10% | `shadow off` |
| H-S1 到 H-S5 | P5 各階段 | 該階段 EA-P5 綠；你調高 `--stage-max` | 放球或投球；S5 要掛網並用膠帶標牆 | S1：後半段位置 ≤1.0 mm、傾角 ≤0.3°、overrun ≤0.5% | 降 `--stage-max`；Stop |
| H-deploy | 任何 `deploy-felix.sh real` | EA-RC 綠 | 無（閘 ok 時） | 90 s 內 `/api/deploy.git == sha`，否則自動回滾 | `deploy-felix.sh real <prev>` |

---

## 4. felix 切換 runbook（P1.10；整合 04 P1.10、03 H0 到 H3、07 P4.2c 與 P4.4、06 P3.10）

**角色分工**：agent 只做唯讀檢查，加上你在聊天中批准的步驟；任何涉及驅動器的動作由你按。

### 4.0 前置條件（T−24 h）

1. `com.stewart2.sim` 服務 main，來自 `~/deploy/sim`，`deploy.log` 顯示 `live`（P4.2c）。
2. 在要部署的 sha 上，EA-RC 全綠（09 §A4）。
3. V9 的 stamp lane 已結束且綠；`provenance.report()` 沒有過期產物。**不要再啟第二個建置**（lane 看門狗會 SIGSTOP 最新工作）。
4. `calimport --dry` 列出 17 列（15 份快照加 2 份 `calibration.pre-*`，V14）。
5. U1、U13 已回答；U4 若未答，知道平台 rig 的 crank 以 `cad/hardware.json:2` 的 108.6 為準。
6. 鄰線（X41b，`tools/lanewatch.sh`）：felix 的看門狗讀 `deploy/endpoints.json` 的 `legsd`（port 8740）。P1.8 退役 legsd 時，它的 URL 必須改成真機 hub 的 status，否則每條 lane 永遠被降級（demoted）。
7. 真機 hub 的 nice 與 QoS 在負載下要驗：`ps -o pid,nice,pri,command` 對 `host.server`（`com.stewart2.real`）為 nice 0、優先級未被 `taskpolicy -b` 降級（lanewatch 只降 `/tmp/sp2-run-` 的 lane 工作樹；hub 不在其中，X43）。
8. 裝置識別（X45）：G474 以 USB 序號指定，不以埠名。felix 上執行 `ioreg -p IOUSB -l` 找出 G474 的 `USB Serial Number`，寫入 `~/sp2-state/env/real.env` 的 `SP2_MACHINE=real:sn:<SN>`。埠名會變（2026-11-29：`/dev/cu.usbmodem11301` → `/dev/cu.usbmodem101`，G474 搬到自己的 root port），序號不變；`real:sn:` 在開埠時才解析（host/machsel.py resolve，tests/test_machsel_serial.py）。

### 4.1 步驟

| # | 誰 | 做什麼 | 檢查什麼 |
|---|---|---|---|
| 1 | agent（唯讀） | 記錄現況：`felix lg st`、`felix lsof /dev/cu.usbmodem11301`、`felix 'ps -axo pid,etime,command'` 對 18706/18708/93979/94302/65180、`felix shasum -a 256 ~/tmp/sp2/calibration.current.json`、`felix ls -la ~/tmp/sp2/calibrations` | 結果存成切換日誌（貼在聊天，不寫進 repo）；`status.txt` 確認 `drives=off`（V9 時是這樣）|
| 2 | 你 | 確認 rig（U13）與平板位置（pose 0 或在支撐塊上）；手放電源 | 若驅動器 on 且平板在高處，**先停手**，走 home、降落位、斷電的正規流程（§3.1 規則 3），不進入切換 |
| 3 | 你 | 回報 24 V 是否目前關閉 | 與「推論」對照（§1）；若 24 V 開著且腿有回應，G474 狀態與 V9 不符，先重跑步驟 1 |
| 4 | agent（你同意後） | 停 client：`felix kill -INT 93979`（skiplanding）。camd 繼續跑，它只是讀一個不再更新的 legs 狀態檔；**此視窗內不要重新指向 camd**（C5） | `ps` 確認 93979 消失 |
| 5 | agent（你同意後） | 停擁有者：`felix ~/tmp/sp2/bin/lg quit`。**絕不用普通 SIGTERM**（V12：felix 的 z-wt daemon 沒有訊號處理）；退路 `felix kill -INT 18708` | 1.5 s 後 `lg quit` 回報 `quit`；`lsof /dev/cu.usbmodem11301` 為空 |
| 6 | agent | **用 `cp` 不用 `mv`**，把 `~/tmp/sp2/calibration.current.json` 複製到 `~/sp2-state/calibration.json`；比對 sha256；再跑 `calimport`（真跑） | 首次寫入 store 把該檔收為 rev 0；history 的 rev 0 與來源逐位元相同；來源檔 `stat` 前後不變 |
| 7 | agent | `deploy/install.sh real`，啟動 `com.stewart2.real`（`--rig` 依 U13） | `host.client --hub real hello`（H1）；`serial.owner` 內容正確 |
| 8 | 你 | 打開 24 V（H1a） | `status`：六顆有限讀值、`link.bad = 0`；必要時 `power clear` 或 reset，直到 G474 為 `off` |
| 9 | 你 | H2：按 Enable | 6 s 內 `on` |
| 10 | 你 | H3：兩段式 Release（在 pose 0） | `off` |
| 11 | 你、agent | H4、H5 | 見 §3.2 |
| 12 | agent | H-P0-2、H-P0-3 | 見 §3.2 |
| 12a | 你（在非落地姿態）、agent | H-P0-4（X45）：turn 連續性的真機閘。韌體為 wire rev 2（連續性）且 P0.8 的主機檢查上線後，重插或重設 G474 一次；要求 (a) 沒有整圈變化，或 (b) 被拒絕並命名的連續性故障。無聲的 ±22.5° 必須不可能。 | 見下方 H-P0-4 說明 |
| 13 | agent | 保留 `z-wt` 與 `lg` 腳本 7 天，期間每天唯讀檢查 `lsof`、`serial.owner`、`/api/deploy` | 7 天穩定（無意外 fault、無 `ForeignWrite`、`lsof` 只有一個開啟者） |
| 14 | agent | 7 天後才跑 P4.4 遷移（來源此時已靜止），再做 P4.5 刪除（U9 要先通過冷藏碟 sha 核對） | 見 §10.6 |
| 15 | 分開的視窗 | P3.10：camd、TCC、skip watch，在 P3.1 到 P3.9 部署後進行 | 見 §3.2 H-P3-* |

### 4.2 中止準則

任何 H 閘未過、`lsof` 看到第二個開啟者、出現 `ForeignWrite`、或任何非預期的 `fault`，立即用 H1 的回滾（步驟：bootout → `lsof` 為空 → `nohup ~/tmp/sp2/bin/lg start`）。回滾不依賴新碼，因為 `lg` 腳本與 `z-wt` 都保留（V13）。

**H-P0-4（X45，turn 連續性的真機閘）**：2026-11-29 的事件（G474 換埠後重置，腿 1、3 +22.5°、腿 5 −22.5° 整圈翻轉，以 `lg zero 1 3 5 16 turn` 修回，備份 `~/tmp/sp2/calibration.before-rezero-20261129.json`）不得再無聲發生。前提：韌體為 wire rev 2（連續性）、P0.8 的主機檢查（last_pose／q_ref）上線。做法：在非落地姿態，重插或重設 G474 一次。通過：(a) 整圈數（turns）沒有變，或 (b) 主機拒絕，並以名稱說明連續性故障（不是靜默接受）。失敗（任一腿整圈變、且無拒絕）：立即 `Stop`，以 `cal restore` 回到前一個 rev，並停止 P1.10；這是 P0.8 失效，不是可接受的結果。回放版本（同一事件的數字 +22.5/+22.5/−22.5 餵給 P0.8 檢查）在 train 併入 main 後補上（X45 第 3 項）。

### 4.3 為什麼是 `cp` 而不是 `mv`

`calibration.current.json` 是舊 daemon 當前用的檔案（`lg start` 把 `SP2_CALIBRATION` 指到它，V13）。搬走它會讓回滾（重啟舊 daemon）找不到檔。複製後舊檔原封不動，回滾零成本。

---

## 5. 每階段回滾

| 階段 | 程式 | 資料 | 執行期 |
|---|---|---|---|
| P0 | `git revert` | history 快照是惰性的；舊讀取者忽略新 key（`calib.py:81-83` 只認 7 個 key） | 無 |
| P1 | revert；舊 daemon 在 P1.8 之前仍在樹中 | `serial.owner` 只是參考性質 | H1 回滾；`z-wt` 保留 7 天 |
| P2 | revert | floor 資產可再產生 | `SP2_SHADOW=0` 或 `shadow off` |
| P3 | revert | store 段落是加法；`cal restore` | 舊 `camd.command` 與 skiplanding 保留到 P4.5 |
| P4 | revert | 來源只複製、不搬動；冷藏碟封存 | `deploy-felix.sh <svc> <prev>` |
| P5 | revert | 刪 ladder 檔即可 | `--stage-max S0` |

**回滾原則**：每個 `P#.#` 是一個 commit，`git revert` 後立刻 push；資料層一律加法式，因此 revert 程式後舊程式仍讀得動新資料。

---

## 6. 驗證策略（已移到 09 §A）

> 原本 6.1–6.8 與 09 §A1–A8 逐項重複（00-R26）。**唯一版本是 09 §A**：驗證分層＝09 A1、合併閘＝09 A2、保真度＝09 A5、重構不變＝09 A6、emu 驗收套件（EA-*）＝09 A4、各工作串測試索引＝09 A3、審查 agent＝09 A7、在哪裡跑＝09 A8。新增的守門測試另見 12 §6 與 13 §A 各卡。

---

## 7. 工作串之間的衝突與裁決（具約束力）

> 引用時一律寫 `10-C<n>`（00-R26）。本表之後的整合裁決在 00-README §5（`00-R<n>`），兩者衝突時 00 優先；11 §4 的 `11-C<n>` 是另一個命名空間，其中 11-C4 已刪除。

| # | 衝突 | 裁決 |
|---|---|---|
| C1 | **切換當下的 rig**：架構寫 legs-apart；P1 DV2 說平板已裝；P2 F6 說 legs-apart 沒有平板；P3 說有平板的照片與桿件 | 使用者決定 **U13**。回答之前，P2.9、H-S 與 board 閘不做任何假設。P3 的命名建議成立：叫它實際的名字（`crank-level` 對 `platform`），P1.7 一次決定改名 |
| C2 | **`cal.*` schema**：P1 是 `cal.trim{leg,delta}`、`cal.zero{legs,theta,turn}`、`cal.current{ma,legs}`；P3 是 `cal.trim{leg,deg}`、`cal.zero.apply{source,…}`、`cal.current{ma:[6]}` | P1.7 直接建立**最終** schema（type 為 `calrun`，12 §3.5、00-R2）：`calrun.trim{leg,deg}`、`calrun.current{ma:[6]}`、`calrun.zero.apply{source:"manual",legs,truth_deg?,expect_rev,keep_fraction?}`。P3.5 只新增 `source:board|skip`。之後不改名、不留別名 |
| C3 | **readiness 位置**：P1.4/P1.5 放進 `hello.modes[]`；P5 維持 `modes[]` 為 `{name,label}` 並加 top-level `hello.readiness` | 從 P1.4 起就用 P5 的形式，格式只定義一次 |
| C4 | **record 動詞**：P1.2 保留 `record` 列；P5 D13 以 `script`/`mode` 的 `record` 欄位取代 `{type:record}` | P1.2 就採用 D13 |
| C5 | **8740 的消費者**：P1.8 把 camd `legs_status`、boardrun、skipwatch、skiplanding 改接 hub client；P3.2、P3.6、P3.7 之後又全部刪或重寫 | P1.8 從 camd 刪 `legs_status`（`boardcal.retime` 已用 run ticks），切換時停 skiplanding（§4 步驟 4）。`boardrun go` 與 `skipwatch check` **凍結、不移植**，直到 P3.6/P3.7。因此 P1.10 到 P3.6 之間板錄製與 skip 檢查不可用（U14）。這避免每個消費者寫兩次 |
| C6 | **影子模組名**：P2 用 `host/shadow/{wiretap,metrics,replay}`；P4 用 `host/twin/…` | 用 P2 的名字（`twin` 已有四種意思）；修正 P4 的引用 |
| C7 | `host/tapes/tapestat.py` 有兩個建立者（P2.4a 與 P4.3c） | 先到的建立它，做成對 `runstat` 的逐位元搬移；後到的只擴充。P4.3c 的 `ticks(which=…)` 與保留最後一筆樣本是加法。單一擁有檔 |
| C8 | **Ghost API**：P2.1 是 `makeGhost(app,{token,opacity,name,order})`；P4.3f 是 `makeGhost(ctx,{tint})`；token 為 `--stage-simghost` 對 `--stage-compare` | 用 P2.1 的簽名；replay 傳 `{token:'--stage-compare'}`；兩個 token 在同一個 hw-console commit 加入 |
| C9 | `reallive.py`（288 行，V17）被四個工作串拆：P1.7（`realrig`、`realstops`）、P2.4c（`companions`）、P3.7（skipmonitor）、P5.2（`realdrive`） | P1.7 一次完成整個拆分：`realrig.py`、`realstops.py`、`realdrive.py`（watch、drive、hold），加 `companions: list` 掛鉤。P2、P3、P5 只往這些檔案新增 |
| C10 | **真機路徑 import 守衛**：P1.8 把 `realsession`、`reallive` 加進 `MODULES`，但它們今天經 `realrecord`→`record`→`plant.plant` 與 `hostframe` 載入 mujoco（[設計 07 F4]） | 把 P4.3d 的 `realrecord` import 瘦身加上 `hostframe` 瘦身提前到 P1.8；模組只在「讓它通過」的同一個 commit 加進 `MODULES` |
| C11 | **電源與身分建構器**：P4.2a 有 `Session.view()`、`machsel.describe()`；P1 有 `powerview.view()`、`hostframe.identity()` | 各只留一個：電源用 `powerview.view`；身分用 `machsel.describe`，由 `hostframe.identity` 與 `/api/deploy` 呼叫 |
| C12 | **順序**：P4.1a（`core/paths.py`）必須在 P0.1 之前（[設計 07 deviation 7]）；架構原本是 P0 先 | M0 包含 P4.1a |
| C13 | **camd 綁定**：`endpoints.json`（07）把 camd 放在 tailnet；P3 D3 綁 127.0.0.1 與 UDS，放在 hub proxy 後 | 用 loopback；P4.1a 修正 `endpoints.json` 那一列 |
| C14 | **sign-off 介面**：P0 `calcli signoff --basis`；P3 `cal.signoff{statement}` | 只有一個函式 `calsign.signoff`。`calrun.signoff` 把 `statement` 映射成 `note`，並要求 `basis` 欄位。誰能呼叫是 U3 與 U-P3-2 |
| C15 | **共用 checkout**：組織規則「同一裝置只有一個寫入者」；memory 註記要用 `git commit --only` | 每條 lane 在自己的 worktree（從 origin/main 切）；熱點檔依 C9 與 §8.3 串行 |

---

## 8. 時程與順序

> **已被 00-README §7 更新**（加入 P1.0、P1.5b、P1.9b、P1.11–P1.13、P2.10、P3.2c、P3.5c、P4.2e，並把 P4.3b／P4.3d 移到 P3.5 之前）。本節保留為原始推導；動工以 00-README §7 為準。

沒有工期資料，所以依相依關係排序，不訂日曆日期。每個 `P#.#` 一個 commit。各 lane 在平行 worktree 進行，合併到 main 串行。

### 8.1 里程碑

| M | 內容 | 出口閘 |
|---|---|---|
| **M0 前置**（全部平行、無相依） | `test_single_source.py` 含完整 `KNOWN`；P5.0 `simhash --mode`；P4.1a `paths` 加 `endpoints.json`（camd loopback、備用埠）；P4.3a hw-console 原子寫入、index、`?vs=` 然後升 pin；P4.7 bench 衛生；P2.1（只有 web） | lint 與 test:changed 綠；記錄四個基準 digest |
| **M1 校準** | P0.1 → P0.2 → P0.4 → P0.5 → P0.6 → P0.3；P0.7 工具（在 felix `--dry`） | EA-P0 |
| **M2 擁有者與部署** | Lane A：P1.1 → P1.2（C2、C3、C4 併入）→ P1.3 → P1.4 → P1.5 → P1.6 → P1.7（C9 拆檔）→ P1.8（C5、C10）→ P1.9。Lane C：P4.1b → P4.1c → P4.2a → P4.2b → P4.2c（sim 升到 main，在 V9 的 lane 之後）→ P4.2d | EA-P1、EA-P1-soak、EA-RC；sim 服務 main ≥24 h |
| **M3 切換** | P1.10，依 §4（H1 到 H5、H-P0-2/3） | 穩定 7 天 |
| **M4 影子與視覺** | Lane D：P2.2 → P2.3 → P2.4a → P2.4b（M1 之後即可，不需 P1）→ P2.4c → P2.6 → P2.5 → P2.7（需 P1.2、P1.5、P1.7）。Lane E：P3.1 → P3.2 → P3.3（M2 之後，只需 P4.1 與 P1.7 的 limits）→ P3.4 → P3.9 → P3.5 → P3.6 → P3.7 → P3.8 → P3.10 | EA-P2 → H-P2；EA-P3 → H-P3-* |
| **M5 記錄** | P4.3b → P4.3c（C7）→ P4.3d → P4.3e → P4.3f → P4.4（M3 加 7 天之後）→ P4.5 → P4.6 | EA-P4；`test_entrypoints`；`KNOWN` 只剩 P5 的項目 |
| **M6 模式** | Lane F 提早（sim 端，從 M0 起）：P5.1 sim 半邊、P5.3 emucam、P5.6 offtick wall。然後 P5.2 → P5.4 → P5.5（需 M3、P3.6/P3.9）→ H-S1 → H-S2 → P5.7 → H-S3 到 S5 → P5.8 → P5.9 → P3.11（受閘） | 各階段 EA-P5-Sk；`KNOWN = {}` |

### 8.2 相依圖

```mermaid
flowchart LR
  M0[M0 前置: single-source 測試, simhash --mode, paths, hwc 原子寫入, bench, P2.1] --> P0[M1 P0 calstore]
  M0 --> C[Lane C P4.1b-P4.2d 部署]
  P0 --> A[Lane A P1.1-P1.9]
  M0 --> D1[Lane D P2.2-P2.4b]
  M0 --> F1[Lane F P5.1 sim, P5.3, P5.6]
  A --> CUT{{M3 P1.10 切換: U1 U13, V9 assets 完成}}
  C --> CUT
  A --> D2[P2.4c-P2.7]
  D1 --> D2
  A --> E1[P3.1-P3.3]
  P0 --> E2[P3.4-P3.9]
  E1 --> E2
  CUT --> E3[P3.10 camd TCC]
  E2 --> E3
  D2 --> H2[H-P2 真機影子]
  CUT --> H2
  CUT --> R[M5 P4.3-P4.6]
  E3 --> R
  E3 --> P5[P5.2-P5.5 然後 H-S1, H-S2]
  F1 --> P5
  P5 --> P57[P5.7, H-S3-S5, P5.8, P3.11]
```

白話：左邊先把測試與工具鋪好（M0），然後校準檔（M1）與部署工具（Lane C）可以同時做；兩者都完成加上你有空，才切換（M3）；切換之後，影子、視覺、記錄、模式才有真機可驗。影子與模式的「模擬那一半」不需要等切換，可以先做完，把真機驗收壓縮成只剩閘。

### 8.3 熱點檔：同一時間只有一個擁有者，依此順序

| 檔案（現行行數） | 擁有者順序 |
|---|---|
| `host/served/reallive.py`（288） | P1.3 租約 → **P1.7 拆檔（C9：`realrig`／`realstops`／`realdrive`）** → P1.11 → P2.4c `companions` → P3.7 → P5.2/P5.4（只改 `realdrive`） |
| `host/served/realcmd.py`（97） | P1.2 → P1.3 → P1.4 → P1.7（`legs`、`calrun`）→ P1.9b（`fw`）→ P1.11（agentArm）→ P2.4c（`shadow`）→ P3.5（`cal`／`calrun` dispatch）→ P5.5（modes） |
| `host/verbtable.py`／`host/routetable.py`（新） | P1.2 建立；之後各步只追加列（推導函式 `host/verbs.py` 同期建立） |
| `host/served/realsession.py`（269） | P0.3/P0.6 → P1.1 → P1.4 → P3.9 → P5.1（刪 `set_mode`、`_balance`）→ P5.5 |
| `host/served/realframe.py` | P1.4 → P1.5 → P2.4c → P5.4 |
| `web/control/main.js`（300） | P1.0（預拆到 ≤285，13 §A1）→ P2.1（+1 行）→ P1.6（降到 ≤280）→ P2.5 → 之後無 |
| `host/live.py`（300） | P1.3（+1）→ P5.1（淨 ≤0） |
| `ident/calfile.py` | P0.2 → P0.4 → P3.4（抽出 `provenance`、`step_status`） |
| `vision/camd.py` | P4.1b（paths）→ P1.8（刪 `legs_status`，C5）→ P3.2（拆檔） |

### 8.4 關鍵路徑

（已依 00-README §7 更新）M0 → P0.1／P0.2／P0.4 → P1.1…P1.13 ∥ P4.2a…P4.2e → [U1、U13] → P1.10 → P4.3b／P4.3d → P3.4、P3.9、P3.5a–c、P3.6、P3.10 → P5.2、P5.4、P5.5 → H-S1。

Lane D 與 F 不在關鍵路徑上，應在 M3 之前就把純邏輯與 emu 部分合併完，讓切換之後只剩硬體閘。

---

## 9. 資料遷移風險

| 資料 | 風險 | 緩解 | 回滾 |
|---|---|---|---|
| felix `calibration.current.json`（平面、7 個 key、`signed_off:true`、`measured:false` 為布林、sign「NOT measured」） | pre-P0 寫入者蓋掉 store 檔；布林 `measured` 讓 `CalFile` 當掉；DV5 拒絕沒有 `signed_off` 的檔 | H0；`ForeignWrite` 加 `calcli adopt`；匯入時正規化 `measured`（P0.2）；felix 檔有 `signed_off`，以 `legacy_signed` 通過 | history rev 0 存逐位元原檔；`cp` 回去 |
| 17 份校準快照 | 遺失或重排 | 逐位元匯入、依 mtime 排序、冪等；來源不動（前後 `stat` 比對） | 刪匯入檔與 index 行 |
| `skip-baseline.json` | 建立在 3 重 twin 上（yaw −120.4°）；lens rms 0.69 px | 匯入並標 `stale`、`twin_suspect`：只報告、零套用 | 來源不動 |
| `board/plate1,2`（沒有 `runs/`） | 照片無法與 legs theta 對上 | 以時間重疊對 run tape 合成 `link.json` [設計 06 F9] | 只是副本 |
| 163 份 tape、102 份 link、約 2.0 G | 被改寫或遺失；98 份 tape 的 `to` 是純量；`dropped` 未知 | APFS clone 加 sha256 複製；`tape/0` 只在讀取端正規化；`dropped` 未知存 `None`；剩餘空間 <2× 就拒絕開始；先封存 tar 加 `.sha256` 到冷藏碟 | `rm` 舊副本 |
| `~/deploy/sp2-live` | 服務中被搬動會讓 `.venv` 的絕對 shebang 失效 | **不搬**（00-R28）：新 sha 另開 worktree，`sp2-live` 原地保留到 sim 穩定 7 天 | 重新 bootstrap 舊 `com.stewart2.twin.plist`（07 P4.2c 回滾） |
| launchd `com.stewart2.twin` 換成 `.sim` | 8730 埠競爭、約 30 s 無服務 | 先 bootout 再 bootstrap；舊 plist 存 `~/sp2-state/legacy/` | bootstrap 舊 plist |
| MANIFEST `services` | `pcheck` 轉紅 | butler 編輯、`bpush`、`pcheck` 在同一個視窗 [設計 07 P4.2c 步驟 6] | revert MANIFEST 編輯 |
| `runs/index.json` 兩個寫入者（8730 與 8731） | tmp 檔名競爭 [設計 07 F7] | hw-console P4.3a 的每 pid tmp 檔名**必須先於** `com.stewart2.real` 寫 runs | 不適用 |
| ladder 證據（新） | 並行寫入；校準變動使其失效 | flock 加原子寫入；簽章排除 `zero` | 刪檔 |

---

## 10. 本檔負責建立的步驟卡

> 對照：10-X1＝09 V-1、10-X2＝09 V-2（＝P5.0）、10-X3＝09 V-3；09 V-4 只在 09。同一件工作，步驟卡以本節為準。

這些是不屬於 P0 到 P5 單一工作串、而是跨工作串的基礎設施。格式：檔案、函式、行為、測試、驗收、commit 邊界、回滾。

### 10.1 X1 `tests/test_single_source.py`（M0；目標 6 的守門員）

- **檔案**：新增 `tests/test_single_source.py`（≤300 行）。
- **行為**：每條規則一個 AST 或 grep 檢查，對應 [設計 02 單一來源表]：
  - `TURN =` 全 repo 只有 1 處（今天散在 `rezero.py:29`、`emu/rig.py:26`、`boardhome.py:43`，見 [設計 02]）；
  - `^MODES =` 只在 `modereg`；
  - `ACTIONS = ("enable"` 只在 `wiremsg`（今天有 2 處：`realcmd.py:18`、`wiremsg.py:22`，V16）；
  - `web/` 內沒有 `const CAN`；
  - `calibration_sha` 只定義一次；`th_q`／`theta_of` 一次；`0.75 *`（ChArUco marker 比例）一次；`lambda sp: plan_path` 一次；`KFSpec()` 一次；`FIRST_SCALE|RUNG =` 一次；
  - felix／oscar 的 IP 字面量只出現在 `deploy/endpoints.json`。
- **機制**：`KNOWN = {規則: "removed by P#.#"}` 只准縮小，與 `tests/test_repo_rules.py:23` 的 `OVER` 同一種模式：新違規失敗；修好而沒從 `KNOWN` 移除也失敗。
- **測試**：自身即測試；另加 `test_known_only_shrinks`。
- **驗收**：M0 第一個 commit 時，現有每一個重複都列在 `KNOWN`，測試綠；每個後續步驟移除它負責的項目；M6 結束時 `KNOWN = {}`。
- **commit 邊界**：單獨一個 commit，不碰其他檔案。
- **回滾**：`git revert`；純新增檔案，零風險。

### 10.2 X2 `vision.simhash --mode`（即 P5.0，提前到 M0）

- **檔案**：變更 `vision/simhash.py`（今天只涵蓋 Balance，`vision/simhash.py:1-7`）。
- **函式／行為**：新增 `--mode balance|catch|return|rally`；`balance` 路徑必須與舊 digest 逐位元相同；其他模式用 `host/perfmodes.py` 的決定性 session 建構（`host/perfab.py:1-13` 描述的同一種建構）。
- **測試**：`test_simhash_balance_unchanged`（對照目前 `main` 上量到的 digest，寫為 per-platform golden；缺 golden 失敗，V3）；`test_simhash_modes_deterministic`（同一機器連跑兩次相同）。
- **驗收**：在 felix 以 `sh tools/run.sh -m 1 1 uv run python -m vision.simhash --mode M` 對四個模式各連跑兩次 digest 相同；四個基準 digest 記入 commit 訊息與 `docs/results.md` 的一列。
- **commit 邊界**：一個 commit。
- **回滾**：`git revert`。後續依賴它的步驟（P1.4、P2.3、P3.3、P5.1）會失去雜湊檢查，必須暫停。

### 10.3 X3 `tools/lint.sh` 的 closure 計數文字（併入 P4.5）

- **檔案**：`tools/lint.sh:18`（「~155 files」）、`tools/closure-guard.py`（加 `--count`）。
- **行為**：說明文字改為呼叫 `--count` 的結果，不再手寫；數字今天由設計實測為 159（V1）。
- **測試**：`test_closure_guard_count_matches_closure` 斷言 `--count` 等於 `len(closure())`。
- **驗收**：`sh tools/lint.sh` 的輸出顯示動態數字；**closure-guard 本身的檔案不屬於 closure**（先用 `closure()` 確認，否則這個步驟要等 stamp day 才能做）。
- **commit 邊界**：與 P4.5 同 commit 或緊鄰。
- **回滾**：`git revert`。

### 10.4 X4 `tests/test_verbs_parity.py`（P1.2，P3.5、P5.5 擴充）

- **行為**：測試名與斷言以 12 §6 為準（`test_every_cli_round_trips`、`test_every_route_is_listed`、`test_every_hint_parses`、`test_no_handwritten_subcommands`、`test_cli_none_has_reason`）：`host/verbtable.py` 的 `VERBS` 每一列有 `cli`，或 `cli=None` 時寫明 `cli_why`；`web/control/**` 的每個 `data-verb` 都對得上一列（`tests/control_verbs.test.mjs`）；`add_parser(` 只在 `host/client/cli.py`。
- **驗收**：三個斷言都綠；刻意刪一個 `cli` 欄位時測試失敗（負向案例，用 parametrize 的假 VERBS）。
- **commit 邊界**：與 P1.2 同一個 commit。
- **回滾**：revert。

### 10.5 X5 `tests/fixtures/playground_msgs.json`（P1.6）

- **行為**：一份訊息清單，同時被 node 測試與 `test_playground_emu.py` 使用，讓 GUI 與 agent 不會漂移；P3.8 加 `cal.*`、P5.5 加 `mode{secs…}`。
- **驗收**：node 與 pytest 讀同一個檔；FD-3（指令對等）以它驅動 sim 與 emu，結果相同。
- **回滾**：revert。

### 10.6 X6 felix 切換（P1.10）與資料遷移（P4.4）

- **P1.10**：步驟、檢查與回滾見 §4、§3。commit 邊界：切換本身不產生程式碼 commit，產生**一份切換日誌**（貼聊天，不寫進 repo）與一個「已切換」的 `docs/entrypoints.md` 更新 commit（在 P4.6）。
- **P4.4**：`tools/sp2migrate.py`（新）；行為：複製（APFS clone）加 sha256 核對 felix 的 `~/tmp/sp2/runs`、`board`、校準快照，來源不動；剩餘空間 <2× 就拒絕；先封存 tar 與 `.sha256` 到冷藏碟（`/Volumes/TOSHIBA EXT`）。測試：`test_sp2migrate.py`。驗收（felix 上，切換 7 天後）：163 份 tape、102 份 link、1 份 zero、`mismatches == 0`、`tape.read` 0 個例外。回滾：`rm` 新副本，來源未動。
- **U9 以前不刪任何 felix 原檔。**

---

## 11. 待使用者決定（只有真正屬於你的取捨）

已去重，涵蓋 02 到 08。「卡住」欄指第一個要等這個答案的步驟。**我的建議一律先寫，若你沒有意見，我就照建議做。**

| ID | 決定 | 選項 | 建議 | 卡住 |
|---|---|---|---|---|
| U1 | 切換的時間窗，你在場 | 自選時段 | **已定（2026-11-28）**：P0 與 P1.1–P1.9 在 sim／emu 做完、emu 驗收綠燈後，agent 通知你約 1–2 小時時段；在那之前 felix 真機不動 | P1.10 |
| U13 | 切換當下 felix 上是否已裝平板（rig） | A 平板已裝（`--rig platform`）／B 腿分開（`--rig crank-level`）／C 不確定，現場看 | C，現場確認；證據目前分歧（C1），所以步驟 2 由你當場回答 | P1.10、P2.9、H-S1 |
| U4 | 從 Shapr3D 重匯 108.6 mm 曲柄的 STEP（鐵律 7：STEP 只能由你重匯） | 現在重匯／延後 | 延後也可以；在那之前以 `cad/hardware.json:2` 為準，P0.6 會拒絕不合的校準 | 平台 rig、P5 |
| U5 | 實體量測腿的對應、方向、sign（felix 校準檔寫著 sign NOT measured） | 現在量／延後；延後則停在 legacy 簽核 | 在 S3 之前量完；之前以 `legacy_signed` 警告運作 | H-P0 簽核、S3 起 |
| U12 | agent 能否在你不在場時操作真機 | 不可以（每個 session 聊天同意）／可以（限定動作） | **不可以**，維持標準規則 2；`power stop` 例外。**系統內強制**：P1.11 `agentArm`（13 §A5）——只能由你在 GUI 武裝（≤ 30 min），未武裝時 agent 的租約動詞被拒（`agent_not_armed`） | H5 |
| U2 | GUI 能否不等 5 s 租約過期，立刻搶走 renewing 的 agent | 能（兩段確認）／不能 | **已定（2026-11-28）：能，兩段確認**；hw-console 先加 `Lease.hand`；只收 `role: "gui"` | P1.3 |
| U3 / U-P3-2 | 誰能強制 release、誰能簽核 | force：僅人類 GUI／agent 也可帶 `--hand-on-plate`；簽核：僅你本人／agent 代簽 | **已定（2026-11-28）：force 僅人類 GUI；簽核僅你本人**（agent 送被拒；P0 `calcli signoff` 要互動式 TTY 並手打 rev 確認，P3.5 後只留 GUI） | P1.6、P3.5 |
| U7 / U-P3-1 / U11 | 版面：工作區切換；Calibrate 當 runbook 導軌；影子顯示為疊合 ghost 加數字 | 每項 A 停靠／B 工作區／C 並排 | B、A、A；實作前先給你 2 到 3 張草圖挑（這類「認得出但講不出」的偏好，不替你賭單一版本） | P1.6、P2.5、P3.8 |
| U6 | camd 的相機 TCC：app bundle 或 Terminal 登入項目 | bundle／Terminal | 先試 bundle，失敗退 Terminal；需你透過 Screen Sharing 點一次授權 | P3.10 |
| U-P3-3 | 重新錄 lens 並重建離開 twin 的基準 | 現在做／延後 | 做（目前基準站在 twin 上，R20） | P3.10 以後 |
| U-P3-4 | skip 自動套用 zero | 開／關 | **關**（R19）；先觀察報告模式一段時間 | P3.10 以後 |
| U-P3-5 | 第一次 board zero 套用 | 你自己按／授權 agent | 你自己按（檢視後 Apply） | H-P3-zero |
| U-P2-1 | 影子在 crank-level rig 上 | 等平板（不做 P2.8）／建 P2.8 | 等平板 | P2.8 |
| U-P2-2 | P2.9 通過後影子預設開啟 | 是／否 | 是 | P2.9 |
| U8 | S1 到 S5 各階段門檻、tilt cap 起點、何時調高 `--stage-max` | 採 08 §4 的建議／自訂 | 採建議並從 S1 起；每次調高由你在聊天中說 | H-S* |
| U9 | 冷藏碟封存核對後，永久刪除 felix 原檔（`~/tmp/sp2/data` 613 筆、`run100*.json`、遷移後的原始 runs） | 刪／保留 | 封存核對 sha 通過後才刪；7 天穩定期之後 | P4.5 的 felix 刪除 |
| U10 | 刪除 1.0 的 `com.butler.stewart` plist 與約 150 MB log（V10：未載入） | 刪／保留 | 刪（純整理，不影響任何東西） | 無 |
| **U15**（新） | playground 用一個網址加 sim／real 切換器，還是兩個網址（8730 sim、8731 real）互相連結 | A 單一網址＋切換器／B 兩個網址＋pill 內互連 | **B**（兩個 hub 本來就是兩個行程，切換器會讓「我現在操作的是哪台」多一層狀態）；動工前給你 2–3 張草圖 | P1.13 |
| **U16**（新） | sim 與 real 兩個 hub 的版本可以差多少 | A real 只能落後 sim、不能超前（落後幅度不限）／B 必須同 sha／C 不限 | **A**：新程式先在 sim 跑；real 只升到 sim 已驗過的 sha；pill 永遠並列兩邊 sha | P4.2b 的部署閘 |
| **U14**（新） | 接受 P1.10 到 P3.6 之間板錄製與 skip 檢查不可用（C5），還是把 P3.6 提到 P1.10 之前 | 接受空窗／提前 P3.6 | 接受空窗；skip watch 今天本來就只報告 | P1.8 的範圍 |

**不問你的事（已替你決定）**：每項一句理由。
- 真機與 sim 分兩個行程（8730／8731）：避免執行期切換造成的狀態洩漏。
- 影子放子行程、tap 抄線上位元組：避免搶 GIL 與 CPU（800 Hz tick）。（原寫「遵守 no-mujoco 規則」是錯的理由：真機行程本來就在執行期載入 mujoco，`host/server.py:41,43`；規則的精確寫法見 02 D6、00-R24。）
- 校準檔只經 `calstore` 寫、舊平面檔仍可開：避免再次丟段落，同時不強迫你遷移。
- 單張照片永不寫入校準：單點量測不足以改零點。
- 重構一律附雜湊證據：「行為不變」要有可檢驗的數字。
- 實作 agent 只用 Sonnet 或 Haiku：專案規則與 memory `model-tiering`。

---

## 12. 未解項與偏離

**偏離計畫處**
- 本任務輸入的 §A 到 §C 引用 `04 §1` 說「felix 的 build 沒有 SIGTERM 處理」；本次實測確認（V12），並額外確認 main 的 daemon 有 `terminating()`，所以切換之後新 daemon 可以安全接 SIGTERM，只有舊 daemon 不行。
- 本次 felix `~/sp2-state` 還不存在（V14），所以 runbook 步驟 6 的目的地要由 `deploy/install.sh`（P4.2）或 P0.1 先建立；若順序顛倒，`calimport` 會失敗，這是 P0.7 的前置條件，不是新風險。

**本檔沒有驗證的事（需由對應步驟的查證閘處理）**
- 24 V 目前是否關閉（§1 推論）；步驟 3 由你當場確認。
- `deploy/endpoints.json`、`host/safety/powerrules.py` 等今天不存在，所有對它們的引用都是 [設計]，不是現況。
- ORIGIN 是否揮發（P0.3 動工前要先查證，[設計 03]）。
- 各測試檔的確切行數與案例數是設計數字，實作時以實際為準，但「新增檔名與案例名」是驗收清單，不可省。
