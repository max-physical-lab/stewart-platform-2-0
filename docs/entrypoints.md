# 操作入口總表（頁面、控制、埠、launchd）

> **心智模型**：一台機器（emu／real）只有**一個擁有者行程**，它是唯一寫入者；頁面與 `host.client` 都只是它的客戶端。要換擁有者先停掉舊的。

## 我想做什麼 → 開哪一個

| 我想 | 開 | 備註 |
|---|---|---|
| 看孿生、拖姿態、跑模式（emu） | `npm run serve -- --camera emu`（`host.server`）→ `/control.html`（Playground） | 使用者操作頁；agent 用 `/agent.html`（唯讀）；`/` 轉到操作頁；頁面先 `claim` 租約才能下指令 |
| 同一頁但接實機 | `host.server --machine real:<dev>` | 同上 |
| 規劃、存動作（Routine） | `/script.html`（只規劃、編譯、存動作，並管理兩台 hub 錄下的 run 資料（標 emu／real：列表、看、下載、刪）；不下令給任何機器，不用租約、不看電源狀態；兩個 hub 共用一份動作目錄）；`host.client routines compile\|get\|save\|delete`。跑它：control.html 的 Script 卡（選已存的動作、Run／Stop；沒有任何參數）或 `host.client` 的 `script` 動詞（`name=routine`、`routine`；不在 home 時主機先回 home） | 一個動作＝一份**已編譯的可執行檔**：生成器＋參數編譯出的取樣表，加上編譯時的條件戳記（動作空間簽章、rig／驅動擬合、tick 率、home、速度與加速度上限、judge）與走過一遍的判定；id 涵蓋表與戳記，存下後不可改（另一個幅度、另一台機器＝重新編譯成另一個動作），存於 `SP2_ROUTINES_DIR`（預設 `<state>/routines`）；每個動作列出它的條件（頁面與 `host.client routines list`）；跑它一律錄製，run 的 manifest 帶 `routine` |
| 錄製、管理、回放 | `/control.html` 的 Recorder 視窗（Components → Monitor；Play＝頁內回放，3D 場景與開著的 Monitor 面板顯示該時刻的錄製狀態，唯讀；`?play=NAME` 直接開啟）；`/replay.html`（只剩獨有用途：`?vs=` 比較、evals 試驗、legs-run、離線檔）；`host.client rec start\|end`、`runs list\|delete\|frames NAME [--t T]`、`routines list`、`run --routine NAME` | 一個 run 是一包：`<state>/tapes/<name>.tape.mcap`（舊 `.tape.jsonl.gz` 只讀、永不寫入）＋`<state>/runs/<name>.json`（`/runs/*.json`）＋manifest；細節見 architecture〈Session 錄製與錄製目錄〉 |
| 無頭 bring-up | `host.client` | `host.client` 與頁面共用租約 |
| 校準檔：狀態、歷史、差異、還原、重蓋幾何戳記、採用 | `uv run python -m host.tools.calcli status\|history\|diff\|restore\|restamp\|adopt\|trim-discard` | 只碰檔案、不碰序列埠；寫入規則見 `workflow.md`〈校準模組 CLI〉 |

## 埠

| 埠 | 誰 | 位置 |
|---|---|---|
| 8710 | `host.server` 預設（127.0.0.1；felix 上綁其 Tailscale IP）；登錄為 `dev` | 任何機器 |
| 8730 | sim hub：launchd `com.stewart2.sim`，服務 `~/deploy/sim`（`deploy-felix.sh sim`）；狀態 `~/sp2-state/sim/`（校正、last pose、視覺紀錄、tapes、runs 是模擬機自己的；12-01 前與 REAL 共用 `~/sp2-state`，SIM 上的 trim／Follow 會寫實機的 calibration.json） | felix，tailnet |
| 8731 | real hub：launchd `com.stewart2.real`，服務 `~/deploy/real`（`deploy-felix.sh real`）；machine 與序列埠由 `~/sp2-state/env/real.env` 的 `SP2_MACHINE` 指定；hub 開放到哪一階（Ladder stage）由同檔的 `SP2_STAGE_MAX`（S1／S2，即 `host.server --stage-max`）指定，未設＝不開任何階段模式（Mode 列的 `stage_max` 提示）；Balance 的相機與球由同檔的 `SP2_CAMERA`（`camd`）、`SP2_BALL`（`hw/ball.py BALLS`；服務未設＝`hw/ball.py BENCH`，檯上的球，SIM、REAL、ident、重播同一個預設）指定；校正 `~/sp2-state/calibration.json`；頁面正上方 SIM｜REAL 切換 | felix，tailnet |
| 8751 | `vision.camd`（登錄為 `camd`，loopback：別台經 hub 的 `/api/camera/*` 與動詞，#1207）；現行由 Terminal 跑 `deploy/camd.command`，見下 | felix，loopback |
| 8711／8739 | `scratch1`／`scratch2`：登錄於 `deploy/ops.json`，無預設服務 | felix，tailnet |

埠與位址的單一來源是 `deploy/ops.json`（`core/paths.py` 讀它）。

## 「sim」的三個意思與兩棧邊界

「sim」在這個 repo 指三件不同的事，寫文件或讀 log 時先分清：

1. **SIM hub（:8730，`com.stewart2.sim`）**：部署在 felix 的服務名（`deploy-felix.sh sim`）。它餵的機器是 `--machine emu`，kind 是 `emu`——emulator + Rust daemon 的 served 棧（link clock，與產線相同的執行路徑）。
2. **模擬 run（`/api/simulate`）**：頁面的模擬回放與 `routines compile` 的預測，跑的是 CMachine（`host/session/simulate.py` 的 `OnMachine`，in-process），不是任何 hub 餵的機器。REAL hub 也裝了同一個 `OnMachine`，但 `plays=False`：只回答 `predict`，不播 scenario、不下令硬體。
3. **頁面 pill 的 `sim` kind**：`web/control/machinepill.js` 在 hello 沒給 kind 時的備用標籤。實際 served kind 只有 `emu`／`real`（`host/contract/verbs.py` 的 `EMU`／`REAL`）；pill 顯示 `sim` 表示「這頁沒接到 kind」，不是一台叫 sim 的機器。

邊界規則（兩棧都保留，因為呼叫者不重疊）：**served = emulator + daemon**（SIM hub、dev hub、agentbench 的 emu 軌、served／safety／link 測試；需要 daemon、wire 或 hub 的測試只能用它）；**offline／batch／replay = CMachine**（unit 測試、Monte Carlo 與各種 eval、ident；需要 seed 確定性、隱藏真值注入或大量 trial 的只能用它）。兩棧共用下層的 C firmware、drives 與 plant（`host/emu/applib.py`、`world.py`、`plants.py`），差在 transport 與 tick 擁有者；`tests/test_sim_stack_parity.py` 釘住兩棧必須一致的結果（冷開機→CONFIG→Enable→一個 min-jerk→hold、trip 故障、整圈 relabel 的 motion-only hold）。

## launchd 與 felix 部署（意圖布局）

模板在 `deploy/launchd/*.plist.in`，`sh deploy/install.sh <svc>` 渲染並 bootstrap；服務殼 `deploy/sp2-host.sh <sim|real|camd>` 讀 `~/sp2-state/env/<svc>.env`，等 tailnet IP，再以子行程跑 `host.server`（camd 則跑 `vision.camd`）；非零結束會崩潰回報，見下。

| label | 模板 | 跑什麼 | 目錄 |
|---|---|---|---|
| `com.stewart2.sim` | `deploy/launchd/com.stewart2.sim.plist.in` | `sp2-host.sh sim`，:8730 | `~/deploy/sim` |
| `com.stewart2.real` | `deploy/launchd/com.stewart2.real.plist.in` | `sp2-host.sh real`，:8731 | `~/deploy/real` |
| `com.stewart2.camd` | `deploy/launchd/com.stewart2.camd.plist.in` | `sp2-host.sh camd`，:8751 | `~/deploy/camd`（現行不用，見下） |
| `com.stewart2.backup` | `deploy/launchd/com.stewart2.backup.plist.in` | `deploy/backup.sh`，排程是該 plist 的 `StartCalendarInterval`，經 uv 啟動（取得寫外接碟的 FDA；碟由 `deploy/ops.json` 的 `backup` 指定） | plist 寫死 `~/deploy/sim/deploy/backup.sh` |
| `com.stewart2.resume` | `deploy/launchd/com.stewart2.resume.plist.in` | `uv run python tools/stages.py resume`，登入時跑一次（RunAtLoad，無 KeepAlive，跑完即結束），無埠 | 主 checkout `~/project/max-physical-lab/stewart-platform-2-0`（WorkingDirectory） |

- **部署＝兩段（使用者 2026-12-12，hw-console#13）**：切換只切換，慢的先備妥。薄殼 `sh deploy/deploy-felix.sh`，執行 hw-console 的 `hwc ops deploy`（`hwc/ops/sh/deploy.sh`；專案的部分是 `deploy/ops.json` 與 `deploy/hooks/`）。
  - **備妥（慢，交給 jobdesk，不佔切換）**：`jobdesk run --why "prepare <sha12>" -c 4 -- sh deploy/deploy-felix.sh --prepare-only <sha|main> [--build-assets|--assets-from <lane 目錄>]`。做 worktree `~/deploy/sp2-<sha12>`、`uv sync --frozen`、素材（`--assets-from` harvest、完整建置〔先 `jobdesk deploy-build <sha>`（jobdesk 選有空間的 Mac：oscar 或 felix，felix 暫停或實機通電時不選；實測尖峰 9.43 GB，#836）：`deploy/build-assets.sh --staged --ship` 在自己的 worktree 建好（差一次 `--repair` 就新鮮的副本〔本機或 felix 的〕直接修、不重建，#915；修不了的整套重建是另一個任務 `jobdesk asset-full`，`deploy-build` 只宣告取用與修復的記憶體並等它，#959）、放進該 Mac 的產物快取，不在 felix 時再由 `deploy/ship-set.sh` 整套送進 felix 的快取（`.whole` 最後到，felix 已有就略過）；之後 `jobdesk deploy-prepare <sha>` 只從快取取、秒級。建置不在 prepare 裡、不持任何部署鎖（#830）；`--build-assets` 是在 felix 自己建的最後手段，`tools/lane.sh` 沿用外層額度，外層不到 4 GB 會整套單行程跑（12-13 space 一步就超過 55 分鐘），所以拒絕〕，否則從正在跑的部署 APFS clone）、以 `assets.repair_cmd`（先 `assets-pull.sh local` 從本機快取與其他 checkout 取相符的一套，再 `assetsfresh --repair`）判定並修復便宜的過期（戳記、`delivery.json`）、`deploy.warm_cmd`（`host.server --check --machine emu`）暖 numba 快取（以目錄為鍵：新版本的第一次 check 實測 25–60 s，felix 12-12 切換 38 s 中佔 29 s；失敗只記 `warm_failed`，不擋）、最後 prune（絕不刪剛備妥的、正在服務的、以及它們的 venv；持 `deploy.lock` 不等待，切換進行中就略過）。log 階段 `preparing`／`building`／`prepared`／`prepare_refused`（不計入切換時間估計）。已在服務的 sha 直接說「already prepared」。
  - **切換（秒級、不進佇列）**：`sh deploy/deploy-felix.sh sim|real|camd <sha|main>`：real 不得領先 sim（U16）→ 就緒檢查 → gate（`drives_on` 拒絕時印出 `power release`；`claimed`＝驅動器關著但有 client 在最後一次指令後 120 s 內，hub 的 `/api/deploy` 回 `claim`，等它過期或 `--force-human`）→ 唯讀新鮮度（`assets.fresh_cmd`，不帶 `--repair`）→ check → `~/deploy/<svc>` 符號連結 → `launchctl kickstart -k` → 輪詢 → 標籤；超時自動切回前一個目錄。**不 sync、不建、不修、不 harvest、不 prune**（切換內 `UV_NO_SYNC=1`）。沒備妥立即 exit 3 並印出上面的 prepare 指令（`deploy.prepare_hint`）；素材過期 exit 4。`--build-assets`／`--assets-from` 給切換是 exit 64。
  - **切換後開著的頁面自己換新**：主機把自己的版本蓋進送出的每個頁面（`host/server.py` `page`），頁面每 2 s 對照所連主機的 `/api/deploy` `build`，不同就自行重新載入（`web/shared/fresh.js`，四頁都有；不必手動重新整理）。
  - 典型流程：`jobdesk run … --prepare-only <sha>` → `deploy-felix.sh sim <sha>` → `deploy-felix.sh real <sha>`。
- **發佈標籤**：每次切換成功（`live`）時，`deploy-felix.sh` 在主 checkout 建一個附註標籤 `deploy/<UTC 時間>-<sha12>`，並推到 origin；標籤名同時記在 `~/sp2-state/deploy.log` 的 `live` 行（`tag` 欄，推送失敗則為 `"none"`，部署本身仍為 live）。`git tag -l 'deploy/*'` 列出全部。
- **回滾（一行）**：把前一個版本的 sha 或標籤名當 `<ref>` 重跑部署，例如 `sh deploy/deploy-felix.sh sim deploy/20261203T101500Z-0123456789ab`（`sim` 換成 `real`／`camd`）。腳本重用既有的 `~/deploy/sp2-<sha12>` worktree、切符號連結、重啟、等它回答新的 sha；成功即 `live` 並再打一個新標籤。`real` 回滾時仍受「不得領先 sim」的閘門限制，先回滾 sim。每個 release 帶自己的 `<release>/.hwc-ops`（備妥時從該次環境複製的 hwc shell 工具，備份與啟動器從這裡取 hwc，不取主 checkout 的 `.venv`，#1091）；早於這項的舊 release（回滾目標）在切換時由它自己的環境補上，**回滾不會因為缺 `.hwc-ops` 被拒絕**。
  - 新鮮度的判定只有一個擁有者 `source/assetsfresh.py`（部署、harvest、assets-pull 都問它），其中含 `collision.npz` 的戳記：判定函式 `twin/tessellation.py` `stamp_problem` 與開 session 拒絕時用的是同一個（#467）。備妥（含 harvest）以 `--repair` 問它，切換唯讀問它：只有戳記過期（產生器程式碼變了、網格沒變）時先跑 `twin.restamp`（約 97 s，key 保留）再判；網格變了仍是過期（exit 4，要 `--build-assets`）。
  - 回滾的切換會唯讀重新判定產物新鮮度，且要求該 sha 的 worktree 與環境還在（prune 只留最新 3 個其他版本）：不在則 exit 3，先 `--prepare-only <sha>`；舊版本的 `web/assets` 若已過期，exit 4 並印出原因，再 prepare（需要時 `--build-assets`）。
  - 不存在的 `<ref>`（打錯或標籤已刪）回傳 exit 64；切換後等待超時仍會自動切回切換前的目錄；切回的版本會被同樣輪詢，它答不出自己的 sha 則 exit 8（log 的 `rolled_back` 行 `live` 為 false，沒有東西在跑），答得出則 exit 6（`live` 為 true）。
  - 查前一個版本：`git -C ~/project/max-physical-lab/stewart-platform-2-0 tag -l 'deploy/*' --sort=-creatordate | head`，或 `grep '"phase":"live"' ~/sp2-state/deploy.log`。
- **camd**：相機的 TCC 授權只給 Terminal，launchd 拿不到（`camd.plist.in` 註解；app-bundle 變體尚未實作）。現行 `deploy/camd.command`（登入項目）在 Terminal 中 `cd ~/deploy/real && sh deploy/sp2-host.sh camd`，迴圈重啟（每次重啟都重讀 `~/sp2-state/camd.command`）；部署的 `live_cmd`（`deploy/hooks/launcher.sh`，#548）在檔案與 `deploy/camd.command` 不同時把它改寫過去，並印出「camd 的 Terminal 迴圈必須重開」：關掉 camd 視窗，再 `open ~/sp2-state/camd.command`（視窗內的迴圈本身不會換成新版）。stdout 與迴圈自己的行進 `camd.out.log`，stderr 進 `camd.err.log`（崩潰回報讀它）。服務殼丟掉呼叫者互動 shell 指到 `/Volumes/` 的建置快取（`UV_CACHE_DIR` 等，felix 的 shell profile）：Terminal 會為「卸除式磁碟」跳權限詢問，無人點則 `uv run` 卡死、沒有 listener、日誌無字（#438，12-07 卡 3 小時）。`deploy-felix.sh real` 上線後會結束執行中的 camd，等迴圈以新部署重開、`/status` 的 `sha` 對上才算完成（#368；沒有 camd 在聽只記一行，不擋部署）。
- **崩潰回報**（#154）：服務殼 `sp2-host.sh` 以子行程跑 host（不再 exec），非零結束（非 launchd 的停止）即呼叫 `deploy/crashreport.sh`：同一服務 1 小時滾動視窗內計數，第 1 次與每第 10 次，以崩潰簽章（致命行去掉數字）在 GitHub 開 issue 或留言（`crash`＋`severity:high`，`gh issue list --search` 去重）；內容含致命行（`"event": "fatal"`）、最後 50 行 log、host sha、機器；只看崩潰的這一個執行個體自己的 log 段（服務殼開跑前寫 `~/sp2-state/crashes/<svc>.run`：開始時間、log 起點位元組、uv 與 python 的 pid；#388、#397、#371 曾引用前一個執行個體的致命行）。被 KILL（137）時簽章取發送者（行程自己發的故障訊號如 134 ABRT、139 SEGV 仍取自己的 log 段，沒有則寫「killed by signal X」）：服務殼自己的 KILL（停止寬限逾時），或 jetsam（這次執行期間寫下、點名本執行個體 pid 的 `/Library/Logs/DiagnosticReports/JetsamEvent-*.ips`），都沒記錄時取這個執行個體自己的致命行（它宣告結束後才被殺；不同致命行分開成不同 issue），連這也沒有才寫「sender unknown」；不拿 log 裡的舊行，也不拿 ERROR 紀錄當原因（失敗中的 hub 一直寫 ERROR 直到被 jetsam 殺）。大於 128 但不是訊號編號的狀態碼（如 200）當一般退出碼。`gh` 不在或連不上時寫 `~/sp2-state/crashes/report-<utc>-<svc>.md` 並在 launchd 的 err log 說明。退出碼仍原樣交給 launchd 重啟。
- **退出碼契約**（#246）：`0` 正常結束；`128+N` ＝ 被訊號 N 結束（host 收到 SIGTERM/SIGINT/SIGHUP 時的第一個訊號決定；`hwc/serve/lifecycle.py` `serve_with_signals`（hw-console；`host/server.py` `main` 呼叫），日誌事件 `signal_received` 記下訊號名），記為「stopped by signal NAME」、不計次、不開 issue。停止集合＝`{1, 2, 15}`（宿主 trap 送出的 HUP／INT／TERM），即 `129`、`130`、`143`；其餘一切非零都是崩潰（`1`、`75`，以及被崩潰訊號殺死的子行程 `134` SIGABRT、`139` SIGSEGV 等），launchd 要求的停止除外。兩個由殼自己判定的崩潰（#375）：`137`＝收到停止訊號後 `SP2_STOP_GRACE_S`（30 s，在 plist 的 ExitTimeOut 60 s 內）仍未結束，殼以 KILL 結束 uv 與其 python（12-05：卡死的 hub 收不到 TERM，launchd 只殺了殼，python 繼續佔著埠）；`70`＝服務答過探測（`deploy/ops.json` 的 `probe`）後連續 `SP2_PROBE_FAILS`（6）次、每 `SP2_PROBE_S`（10 s）沒回應，殼以同樣方式停掉它。兩者都計次、開 issue。
- **Rust 硬即時控制守護行程 `sp2-daemon`（唯一的執行路徑）**：將 800 Hz 控制迴圈、IK／FK、時鐘擬合、修剪（trim）、5,000 deg/s² 加速度保護與 POSIX 串列埠讀寫放在獨立的 Rust 行程（`rtcore/`），Python hub 只負責頁面、視覺、軌跡規劃與錄製。在 macOS arm64 上執行 `sh deploy/build-rtcore.sh --ship` 即可依 `rtcore/` 雜湊建置並推送快取執行檔到 `felix:~/.cache/sp2-rtcore/`；`deploy/hooks/env.sh` 自動帶入 `SP2_DAEMON_BIN`，實機與模擬機都經它啟動。
- **felix 現況**（2026-11-30 14:xx）：與意圖布局一致：8730＝`com.stewart2.sim`（`~/deploy/sim`）、8731＝`com.stewart2.real`、`com.stewart2.backup`（每 4 小時 :20）皆已載入（`com.stewart2.lanewatch` 於 2026-12-14 退役，plist 在 `~/sp2-state/legacy/`：實機使用中的保護改由 jobdesk 做）；`com.stewart2.twin` 已退役（plist 在 `~/sp2-state/legacy/`，`~/deploy/sp2-live` 留作回滾 7 天）。唯一例外是 camd：經 `camd.command` 在 Terminal 跑（相機 TCC），啟動時 `cd ~/deploy/real`，所以重啟才會換成新部署的程式碼。以 `launchctl print` 與 `ls -l ~/deploy` 為準。

## 互斥（同一顆 G474）

`host.server --machine real:<dev>` 會獨占序列埠。所有開序列埠的程式都經 daemon 的 `rtcore/crates/sp2-daemon/src/serial_port.rs`（flock＋TIOCEXCL 獨占），第二個會在序列埠層被拒。**一次只開一個。** emu 模式下各擁有者各自起一個 emulator，互不相通。

## 重複與撞名

- **操作面**：`web/control/` 與 `host.client power` 各帶一套 enable／release／stop 安全規則。要收斂時以「一台機器一個擁有者、頁面是客戶端」為準，不是合併檔案。
- **量不同東西的「延遲／誤差」**：`host/tapes/tapestat.py`（指令→讀回，每次 run 結束都算）、`bench/metrics.py`（擷取檔解碼）、`ident/latency.py`（相機曝光→主機）。

## bench/

只剩擷取與載荷分析：`metrics.py`（擷取檔指標）、`plots.py`／`plot_style.py`（學術格式圖）、`load_inertia.py`／`load_report.py`／`load/`（載荷慣量）、`results/`（歷史結果）。

## 進入點登錄（service／lab）

完整登錄（含 library、tool、study、build、client、analysis）在 `deploy/entrypoints.json`；`tests/test_entrypoints.py` 檢查它與程式碼一致。`owner_check`：碰硬體的 lab／service 必須先確認對應擁有者（serial／camera）。

| 路徑 | 角色 | owner_check |
|---|---|---|
| `host/server.py` | service | serial |
| `vision/camd.py` | service | camera |
| `ident/camlatency.py` | lab | serial+camera |
| `vision/snap.py` | lab | camera |
