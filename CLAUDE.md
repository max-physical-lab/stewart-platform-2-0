# Stewart Platform 2.0 — 給所有寫程式的 agent 的契約

> `AGENTS.md` 是本檔的 symlink。任何 coding agent（Claude、Codex、Gemini、ChatGPT 或其他）都照這份做事：不依賴某家廠商的 hook、skill 或工具名，只用這裡列的指令。細節在 `docs/`，本檔只放規則、指令與指標。讀完約五分鐘。

## 0. 三分鐘上手

- **專案**：第二代 Stewart 平台（腿的關節拓撲只寫在 [`docs/mechanism.md`](docs/mechanism.md)〈拓撲〉）。Shapr3D STEP → Python CAD pipeline → MuJoCo 模擬 → 主機 `host/`（唯一擁有機器的行程）→ 四個瀏覽器頁面。機構從零設計，**不照搬 1.0**（`~/project/max-physical-lab/stewart-platform`，無程式碼相依；知識在 [`docs/hardware/`](docs/hardware/README.md)）。
- **先讀**：[`docs/architecture.md`](docs/architecture.md)、[`docs/mechanism.md`](docs/mechanism.md)；頁面與埠：[`docs/entrypoints.md`](docs/entrypoints.md)。
- **幾何**：建置曲柄 108.6 mm（真相源 `cad/hardware.json` `crank_len`，經 rig JSON 實現）；CAD 原為 68.8 mm，幾何從 CAD 量、不照搬 1.0 的 73 mm。
- **馬達已定**：MKS SERVO42D（使用者 2026-10-18）；模擬用 42D 實測擬合模型。
- **瀏覽器 viewer、FK、服務骨架在 hw-console**（`hwc`；依賴宣告在 `pyproject.toml`，git rev 釘在它的 `[tool.uv.sources]`）：改它要在 hw-console 做、過它的閘、commit 進它的 main，再升 pin（流程：[`docs/workflow.md`](docs/workflow.md#推送閘)）。

## 1. 目前計畫（12-17 起，依序）

**目前目標（使用者 12-22）**：① 平衡研究（下方階段 3）在 hub 交回後重開；② 收斂（§9）改為背景小規模維護：只修主線紅測試與平衡實驗實際撞到的問題，不再主動掃描、不開新的大改動。Rust 取代 Python 執行器已完成（#1303）；仍在收尾的安全修正先 land。目標以本段為準，協調者不再逐一轉達；本段改了，執行中的 session 在下次壓縮或重開時讀到。

前一階段的出口條件沒過，後一階段的實機實驗不可信。

- **0 量測**：8 項健康指標（清單由協調者定義，不在本 repo）每天自動產出；算不出來就寫「未量測：原因」，絕不寫 0。出口：連續兩天 8 項都有數字。
- **1 板子保證安全**：主機沉默超過 `FW_USB_QUIET` 後板子保持，必須收到明確的新動作請求才再動（#1199）；故障注入測試（#1118）。出口：實機上主機刻意停 1 s／5 s，板子每次保持且不續走。Python 即時迴圈已刪除（#1303），只留 rtcore。
- **2 零點自我修復**：不再放校正板。靜止只判整圈，近 home 才判小數並信任；「整圈已證」只准 Enable＋慢速回 home（#1030、#1191）。出口：實機刻意斷電後無人介入恢復到可信零點。
- **3 平衡**：線上估計球的性質，不靠 `--ball`（#967、#985、#1087、#1161）；球偵測評測集（#1168、#1016）。出口：實機上球的三種測試爬到 `G6 H6 F6`（分級表：[`docs/workflow.md`](docs/workflow.md#球的測試)）、換球零校正。
- **4 代理操作**：agentbench 每版在實機跑一輪，持續進行。

重寫一律帶著量測搬（規則 11）。基礎設施（jobdesk、codemap、agentbench）凍結新功能，只修壞的。

## 2. 鐵律

編號固定：程式與測試以「CLAUDE.md 規則 N」引用。

1. **Python 一律 `uv run`**（依賴用 `uv add`）。不裸呼叫 `python`／`python3`。Node 只跑 ESM 測試與靜態伺服。
2. **模組一個職責**。`.py` 以 AST 語句數警示（`test_repo_rules` 警告，不設行數硬上限）。不為湊行數把一個類拆成共享隱藏狀態的 mixin。
3. **耗時操作進 jobdesk 佇列、背景跑**：build 約 6–9 分、整合 pytest 約 25 秒、任何超過約 10 秒的指令。直接在本機跑重工作不經佇列即違規（見 [運算](docs/compute.md)）。`pytest` 在非 jobdesk 任務內會被根目錄 `conftest.py` 拒絕並印出正確指令；`SP2_NO_JOBDESK='<why>'` 是寫入紀錄的逃生口。
4. **結構要親眼看過**：零件是什麼、怎麼連，必須在 viewer 隔離或上色渲染確認。只看特徵數據的結論標「未經目視確認」。
5. **過程影像全保存**：有意義的截圖依序存 `docs/process/NN-描述.jpg`（截圖 .jpg；繪圖產出 .png），並在 `docs/process/README.md` 加一行。
6. **四個頁面，操作分開**：agent 頁（`web/agent.html`）唯讀，不加按鈕、滑桿、OrbitControls、事件處理器。UI 只加在 `web/control.html`、`web/replay.html`、`web/script.html`；共用模組不加輸入處理。**控制只在 `host/`；頁面不跑 IK**，只依主機送來的關節向量組 FK。
7. **STEP 與生成物不准手改**：`cad/simplified.step`、`cad/arm.step`、`cad/full_gearbox.step` 只能由使用者從 Shapr3D 重匯；`cad/608zz.step` 是供應商模型。`web/assets/` 是建置產物，不入庫。幾何數字只取自 `rig.json`，JS 不寫死。
8. **推進 main 只經 GitHub merge queue**：commit 後在自己的 checkout 跑 `sh tools/ship.sh`——它 regen＋format（改到的生成檔另成一個 commit）、push 分支、開（或沿用）PR 並啟用 auto-merge（rebase）。**不** `git push` 到 main。ship 退出碼：0＝已入佇列（印出 PR URL，合併由 GitHub 報，不必等）；1＝本機退回，照輸出修好、commit、再 ship；75＝GitHub/工具出錯，重跑。閘是 required check `lint`（`tools/lint.sh`，含 `ruff format --check` 全 repo）：ship 先以 `jobdesk lint` 判同一閘（雲端已對這組 commit 跑綠就不再跑；紅就退回、什麼都不 push），再以 `jobdesk test` 跑本分支觸及而雲端還沒跑綠的測試（`source.affected --depth 2`；佇列只判 lint，紅測試在這裡擋下，什麼都不 push），入佇列後在 rebased 的 commits 上再判一次，過了才合併；GitHub 上 `pull_request` 的同名 job 是秒級 no-op 成功，不重跑整閘。合併後遠端分支自動刪除（`delete_branch_on_merge` 已開），刪掉本機 worktree 並 `git pull --rebase`。細節：[推送閘](docs/workflow.md#推送閘)。
9. **數據說話**：結論附量測值或渲染圖；不確定就說不確定。
10. **pose 控制只有三類入口**：即時（`stream`、`balance`）、`move`（含 `park`）、`script`（先編譯軌跡）。新功能接到這三類動詞上；不自寫驅動腳本，不直接改 `host.mode`。守門：`tests/test_one_implementation.py` 的 `MOTION_INSTALLS`。
11. **重寫即遷移，必須帶量測**：遷移完成時，舊檔、開關與對映清冊留在 git 歷史中（已完成的 rtcore 遷移見 [`docs/parity/README.md`](docs/parity/README.md)）；退役路徑由 tombstone 測試守護（`tests/test_python_runner_retired.py`，lint 的 Tier-2），回來即失敗、無 trailer 豁免。新的即時行為只進 rtcore（#1303）。違反例：#1272（Rust 核心漏掉 G474 HEALTH 量測，指標歸零）。新的重寫遷移須先訂定守護方式再動工。
12. **問題只在 GitHub Issues**：發現 bug、測試失敗、技術債、風險、或文件與程式不符，當下在該 repo 開 issue（`gh issue create`），不要只寫在回報、docs、memory 或 TODO 註解。標題寫一句話根因；內文寫出錯的 repo 路徑（產品檔在前、測試檔在後）、證據、建議修法；標 `severity:high`／`severity:mid`／`severity:low`。修好的 commit 訊息寫 `Fixes #N`。
13. **沒有靜默退路**：任何退路（fallback）只能是 (a) 明確設定：具名、使用時寫進紀錄、status 看得到；或 (b) 直接失敗，並印出修復指令。
14. **註解只寫程式說不出的「為什麼」**：行間註解預設不寫，只留給反直覺的演算法、硬體或韌體限制、量測數字、刻意的 workaround；不寫「做了什麼」。不寫變更歷史（新增、修改、修復、「現在」、「之前」）：那屬於 commit message 與 issue。檔頭與 docstring 只寫職責與公開契約（輸入、輸出、不變量、實際會拋的錯），不寫作者、日期、修辭；不宣稱程式沒做到的保證。先用命名、型別、拆小函式表達意圖。閘：process（審查時退回）。

## 3. 多個 session 共用一個資料夾時

同一資料夾可能有多個 session 同時在改；共用 checkout 的未提交變更屬於別人。

- **自己開 worktree**（從 origin/main 切）：在共用 checkout 執行 `git fetch origin && git worktree add <資料夾>/.wt-<名稱> -b <名稱> origin/main`，然後 `cd` 進去，跑 `npm run bootstrap`（uv sync、npm ci、生成物拉取；拿不到就停下並印出原因，rc=1）。**不要複製另一個 checkout 的 `web/assets`**（可能落後一個條款，#451）。之後所有 git 與 jobdesk 指令都在自己的 worktree 跑。
- **共用 checkout 上禁止**：`reset`、`checkout`、`clean`、`stash`（裸 `git stash` 會動到別人的 stash）、`commit`。
- **結束**（PR 合併後）：遠端分支由 `delete_branch_on_merge` 自動刪；本機 `git worktree remove <路徑>`、`git branch -d <名稱>`。不 `push` 到 main。

## 4. 怎麼做

| 要做什麼 | 指令（一律從自己的 checkout 送出） |
|---|---|
| 乾淨 checkout 到可跑測試 | `npm run bootstrap`（產物不新鮮時會停下並印原因；產物由 `jobdesk deploy-build <sha>` 建，不在 bootstrap 內建） |
| 跑一個測試檔 | `jobdesk test tests/test_x.py`（背景；可一次多檔）。`jobdesk tasks` 列出全部宣告任務 |
| 全套 pytest／`npm test` | 不跑，除非使用者要求。分支觸及的測試由 `tools/ship.sh` 在送佇列前跑（紅就退回） |
| 推送閘（lint） | `jobdesk lint`（背景）。等於 `npm run lint` 的排隊版本 |
| 推進 main | commit → `sh tools/ship.sh`（印 PR URL 即回，不等合併）→ 看退出碼（規則 8） |
| 部署 SIM | 先 `jobdesk deploy-build <sha>`（產物不在快取時；建好才有素材）→ `jobdesk deploy-prepare <sha>`（慢，排隊、備妥，取用快取的素材）→ `jobdesk deploy sim <sha>`（秒級切換，不排隊）。三步都背景跑，順序不可換。REAL 不得領先 SIM，先 SIM 後 REAL |
| 本機模擬主機 | `npm run serve`（預設 emu）；預覽：`uv run python -m host.server 8710 --camera emu` |
| 實機 | `jobdesk real -- sh <腳本>`；實機一律經 jobdesk 取得 bench 權杖（[compute](docs/compute.md#實機realjobdesk-real)） |
| 球的測試（分級，越來越難，爬到失敗為止） | 模擬 `uv run python -m evals.balltests G`；實機 `jobdesk real -- uv run python -m evals.balltests G --hub real`（[workflow〈球的測試〉](docs/workflow.md#球的測試)） |
| 腳本、客戶端、bring-up | `uv run python -m host.client [--hub dev\|sim\|real] <動詞>`；`verbs` 列出全部動詞（[bringup §1.2](docs/bringup.md)） |

其餘指令與旗標：[`docs/workflow.md`](docs/workflow.md)。

## 5. 實機（REAL）

每條是規則，後面是守它的閘（沒有閘就寫 process）。細節與數字只在連結的文件。

- **一次只有一位實機操作者**：取得 bench 權杖才能動機器（`.jobdesk.toml` `[task.real]` `exclusive = "bench"`）。閘：jobdesk 獨占權杖（[compute](docs/compute.md)）。外部 agent 碰 REAL（`jobdesk real`、`host.client --hub real` 的動詞）只在**使用者直接指示**時做：process。
- **REAL 不領先 SIM，REAL 只部署已在 SIM 上跑過的 sha**：閘：`deploy/deploy-felix.sh` 的「real 不得領先 sim」（U16，[entrypoints](docs/entrypoints.md)）。
- **馬達電源平常開著**：用完只 `park`／`power release`；`power motor off` 只用於當機、卡死、斷電測試（[lessons-from-1.0](docs/hardware/lessons-from-1.0.md) 的 2.0 例外）。閘：process。
- **故障時保持在量到的姿態、保持上電**：G474 的 fault 送保持值、不回落（[g474-delivery](docs/hardware/g474-delivery.md)、[controller-g474](docs/hardware/controller-g474.md)）。閘：韌體（硬體側，不是 repo 測試）。
- **釋放在任何姿態都安全，但只收 lease 持有者的，曲柄還在動時會被拒（fault 除外）；Stop 每頁都能送，只要 G474 連著就不會被拒**：兩者的完整規則只在 `host/safety/powerrules.py` 檔頭。停止列永不鎖（[pitfalls](docs/pitfalls.md) 停止列；`tests/control_gate_table.test.mjs` 釘住 Stop 列）。Release 的安全：process。
- **零點只經 `host/calrun/` 的寫入動詞，不手改**（`Cal.zero` 在 `host/cal/calibrate.py` 的 `Cal`，檔案由 hub 寫）。閘：`tests/test_write_path_guard.py`（每個寫入者要受 Stop 檢查守住，或列入 EXEMPT 並寫理由）；手改檔案沒有閘：process。整圈與小數的界線見 [bringup §1.1](docs/bringup.md)。遇到「板子看起來偏」先交給**實機操作者**（現在拿著 bench 權杖的人，由使用者指定；見 [compute](docs/compute.md#實機realjobdesk-real)），附上偏差的關節、姿態與量測值（規則 9），不在 agent 這裡改零點。
- **燒錄前**：先降落（[lessons-from-1.0](docs/hardware/lessons-from-1.0.md)），驗映像（rc、mtime、新符號）並確認無人在場時也能回去（DFU 救援，[controller-g474](docs/hardware/controller-g474.md)）。閘：`tools/fw-flash.sh` 以 `<image>.fw_id` 的 sha256 驗映像身份（無檔或不符拒絕燒錄，#1564），並檢查 rc、被切斷的燒錄可續燒。燒錄不中斷：process。
- **REAL 紀錄全部保留，影像不進 git**：紀錄在 `~/sp2-state`（repo 外），`com.stewart2.backup` 把它備份到 `deploy/ops.json` 的 `backup` 指定的碟（`dest`，再鏡像到 `mirror`；排程與服務見 [entrypoints](docs/entrypoints.md)）。閘：備份為 launchd 任務；影像不進 git 由 `.gitignore` 的影片副檔名（`*.mp4`、`*.mov`、`*.avi`、`*.webm`、`*.mkv`、`*.m4v`）與 `tests/test_repo_rules.py::test_room_footage_is_git_ignored_and_untracked` 守門。「永不刪」是使用者規則：process。

## 6. 文件地圖

| 檔案 | 內容（只有這個檔寫這件事） |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | pipeline、真相源、id／命名、viewer API |
| [`docs/mechanism.md`](docs/mechanism.md) | 關節拓撲、幾何、慣例、IK |
| [`docs/mechanics.md`](docs/mechanics.md) | 齒輪箱、SERVO42D 模型、力學、最佳化 |
| [`docs/simulation.md`](docs/simulation.md) | MuJoCo 模型、驗證、佔位值清單、plant |
| [`docs/balance-limits.md`](docs/balance-limits.md) | Balance 極限：指標、基準、Monte Carlo 結果 |
| [`docs/impulse-singularity.md`](docs/impulse-singularity.md) | 衝擊與 Type-2 奇異 |
| [`docs/geometric-identification.md`](docs/geometric-identification.md) | 相機校正曲柄：誤差傳播、模型取捨、驗收 |
| [`docs/slip-pipeline.md`](docs/slip-pipeline.md) | 滑齒偵測、相機復位與 IMU 警報 |
| [`docs/workflow.md`](docs/workflow.md) | 指令全說明、推送閘、預覽、CAD 更新、git 規則 |
| [`docs/compute.md`](docs/compute.md) | jobdesk、lane、felix |
| [`docs/entrypoints.md`](docs/entrypoints.md) | 行程、埠、launchd、部署、頁面角色 |
| [`docs/pitfalls.md`](docs/pitfalls.md) | 已踩過的坑：原因、數字、守門測試 |
| [`docs/decisions.md`](docs/decisions.md) | ADR |
| [`docs/bringup.md`](docs/bringup.md) | 實機 bring-up、校準、系統鑑別、硬體需求 |
| [`docs/hardware/README.md`](docs/hardware/README.md) | 硬體清單、待定項、手冊索引（碰硬體前讀 `lessons-from-1.0.md`） |
| [`docs/process/`](docs/process/README.md) | 建構過程截圖與結論 |
| [`docs/parity/`](docs/parity/README.md) | 已退役的遷移機器與 tombstone 守護說明（規則 11） |

## 7. 待使用者決定（只有這類才問）

唯一清單是 [`docs/bringup.md` §8](docs/bringup.md#8-open-items-for-the-user)（8 項，已逐項對照文件與程式）；本檔不重列，避免兩處各寫一份。

## 8. 坑

每條坑的原因、數字與守門測試只寫在 [`docs/pitfalls.md`](docs/pitfalls.md)。本檔不列坑；新坑寫進那裡。

## 9. 收斂模式（convergence）

目標：降低之後改這個系統的成本。刪了多少行、關了多少 issue 都不是指標。每個改動先答四題：① 這東西還需要存在嗎？② 這個職責已由別處擁有嗎（一個動詞一個擁有者）？③ 下一個 agent 更容易理解、改、驗證嗎？④ 下一個 agent 不讀原始碼、不繞過工具，就能用它嗎？

- **觸發**：量測（`tools/dailyreport.py` 的 metric 4「Issues」，本 repo，維護者為 daily-report session）。滾動 24 小時 closed < opened，或未關 issue 比昨天多，或有 `severity:high` 超過 72 小時。觸發時：每個 session 先做最舊的 open high；不開新功能範圍；發現的問題仍要開 issue（不得壓下），但同根因改附加到既有 issue，不另開。閘：measured（daily report metric 4）。
- **動工前**：先做唯讀影響地圖（誰呼叫、誰寫），再出最小 diff 計畫；不順手改無關檔。閘：process（無檢查：影響地圖是判斷，不可機械化）。
- **Chesterton 柵欄**：刪奇怪或舊的程式前，讀 `git log`／`blame` 與所有呼叫者；意圖不明就標「unknown」並問 Agent0，不猜。閘：process（無檢查：意圖要讀歷史與呼叫者才知道）。
- **重構與行為變更分 commit**：重構 commit 不改任何測試斷言；重構中發現的 bug 另開 issue 與 commit。閘：`tools/test_weaken_check.py`（主旨為 `refactor…` 或 trailer `Refactor: true` 的 commit，若改到任何斷言、skip 或測試定義即失敗，無論有無 trailer）。
- **爆炸半徑**：本地死碼、單模組去重、新測試、過期文件修正可直接做；公開 API／CLI／動詞契約、資料或設定 schema、增刪依賴、跨模組重組，先給 Agent0 一段計畫再 land。REAL 安全與不可逆步驟仍依 §5。閘：process（無檢查：從 diff 分不出是否改了公開契約）。
- **測試不得為綠而改**：不刪、不弱化斷言。閘：`tools/test_weaken_check.py`（commit 移除或改寫斷言、新增 skip（`pytest.mark.skip`／`skipif`／`xfail`、`pytest.skip(`、`#[ignore]`、`it.skip`、`test.skip`）、或淨減測試定義，需 trailer：整個移除或 skip 用 `Test-removed: <feature gone | covered by <path>::<test>>`（`covered by` 的路徑必須存在於該 commit）；改寫斷言用 `Test-changed: <why> (Fixes #N | Refs #N)`；純搬移與改名不需要）。範圍 `tests/`、`rtcore/**/tests/`、`rtcore/**/src/`（僅含 `#[cfg(test)]` 的檔）、`firmware/*/test/ut_*`，清單在工具的 `SCOPE`。**已知限制**：語意上放寬一條未改的行（例如容差常數）檢查不到，這是 process（無檢查：需要理解數值意義）。
- **預設關閉的選項旗標是債**：實驗結束時只留一個實作（預設開並移除旗標，或刪程式）。閘：process（無檢查：「實驗已結束」是判斷；旗標本身可 grep，之後再考慮）。
- **工具輸出**：成功時安靜；失敗時明確並附修復指令。閘：process（無檢查：輸出格式沒有測試；各工具自己守）。
- **回報格式**：結尾附前後驗證指令與其輸出、改動摘要、殘餘風險。閘：process（無檢查：回報是散文）。
- **not planned／duplicate 關閉**：需附可檢查的理由（日報分列，Agent0 稽核）。閘：process（無檢查：理由是否充分由 Agent0 稽核）。

## 10. 協作（Collaboration）

- **一個議題一個主場**：每個問題只在一個 issue 處理，且只貼一個 `owner:*` 標籤。
- **邊界上自決**：只有動到他人負責的檔案、API／schema／依賴變更，或 REAL，才升級給 owner；其餘自行決定，並寫明理由。
- **主張附證據**：結論附量測值、job id 或 commit；沒有證據的，寫成假設。
- **一次一個變更在途**：每個 owner 在前一個變更 land 或退回前，不開下一個。
- **狀態由工具產生，不手寫**：進度與紅綠來自 daily report、jobdesk board 等工具；文件不寫會過期的狀態。

## 11. 節奏（Pace）

- **不設日期期限**：用進入條件代替（例：「gate 已在 origin/main」）。
- **做完、land、看過下一個結果，才疊下一件**。
- **每個 session 排隊的 jobdesk 任務最多 30 個**。
- **流程依風險分兩層**：安全相關（REAL 動作、故障偵測與保持、零點寫入、韌體、即時迴圈）land 前要同儕審查加 mutants；其他改動直接 commit＋`sh tools/ship.sh`，lint 與觸及的測試就是全部的閘，不派審查、不做 mutants、合併後不另跑檢查。
