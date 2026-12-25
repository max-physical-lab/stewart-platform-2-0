# 日常流程：指令與工具

> 由 CLAUDE.md §4〈怎麼做〉展開。每個指令在 CLAUDE.md 只有一行；這裡是完整說明（時間、旗標、輸入輸出、過期規則）。重工作從 oscar 背景交給 `jobdesk`。用 `jobdesk tasks` 查已宣告的任務，用 `jobdesk board` 查放置與等待原因。送件與計時細節見 [`compute.md`](compute.md)。

## 生成物

- `npm run bootstrap` — 乾淨 checkout 一條指令到可跑測試：`uv sync --frozen`、`npm ci`，生成物不新鮮時先試 `tools/assets-pull.sh local`（本機已有且判定新鮮的整套：`~/.cache/sp2-products/sets`（建完由 `source/publish.py` 留下）、本 clone 其他 checkout、部署建置；秒級、不排隊），再依序試 `tools/products-fetch.sh`（felix main 發布到公開 release `products` 的最新歸檔，HTTPS、sha256 驗證、在暫存區先判定新鮮才放入；由 `.github/workflows/products.yml` 在 felix main 新鮮時發布；只差 delivery.json 或 ball_lag.json 時，先從分支 `cloud/made` 取別台機器為同一組輸入量好的表（`tools/products_made.py`：鍵是判定所比的條款與輸入內容，sha256 驗證，每種表留最新 20 份，只追加、不 force push），再判定一次）、`tools/assets-pull.sh felix`（felix main 的副本；它落後一個條款版本時改取 felix 最新三個部署建置 `~/deploy/sp2-<sha12>`，各自先判定對本 checkout 新鮮才放入），都不行就停下（rc=1），印出判定理由與佇列中的建置：bootstrap 不自己建（#891：從零建是單核數小時）。生成物由 `jobdesk deploy-build <sha>`（先 push）建，成品放進上面查得到的地方，跑完再跑一次 bootstrap（`here` 規則讓整條 bootstrap 留在送件那台）。**新 worktree 用同一條（或單跑 `sh tools/assets-pull.sh felix`），不要複製另一個 checkout 的 `web/assets`**：那份可能落後一個條款（#451：本機起 hub 時 provenance、delivery.json、clearance.npz 三道檢查依序拒絕）。
- **雲端 session（乾淨的 Linux，沒有 jobdesk）** — 同一條 `npm run bootstrap`（乾淨機器約 40 秒，再跑一次 6 秒；第一個測試另外要編譯 numba 核心，單核約 2 分多，`tests/kernwarm.py`）。它另外補齊淺 clone 的 git 歷史、建 `sp2-daemon`、用 apt 裝測試要跑的 zsh、rsync、zstd、ifconfig，三者與 `uv sync`、`npm ci` 並行。`cloud/made` 還沒有這組輸入的表時，第一台機器用 `tools/products-fetch.sh --repair` 量測（4 核約 3 分鐘）並推上去，其他機器只下載；同時開很多台之前，先讓一台跑完 bootstrap。
  之後跑整套：`SP2_NO_JOBDESK='cloud session: no jobdesk' uv run pytest -q -n 4 -m 'not timing'`。`timing` 標記的測試要一台沒有別的工作的機器，在這裡的紅不算數。
- `npm run assets` — 背景跑，管線 `tools/stages.py` 的 `assets`：`build` → `display`（`npm run display`：頁面用的 model_display.glb，#488）→ `servo` → 〈space 段〉 → `delivery`，全部生成物（乾淨 checkout 跑測試前必跑）。每階段 log 與心跳在 `design/out/stages/`；`uv run python tools/stages.py status assets` 看進度；卡死（無輸出、無 CPU 30 分）自動殺。
- `npm run build` — 背景跑：顯示網格 model.glb、MJCF、與 space/ 判定用的碰撞網格 collision.npz（只存參與碰撞的零件；每片三角形量過的 slack，一對以兩件各自的最大 slack 判；每件另帶 0.1 mm 的憑證網格與 eps，`twin/deflection.py`）。網格不變的產生器改動只需 `uv run python -m twin.restamp` 重蓋戳記，key 不變、動作空間不重算。規則不命中或幾何檢查沒過就直接失敗，不會寫出半套資產。
- `npm run servo` — bench 數據 → SERVO42D 模型擬合（`mech/servo_fit.py`）→ web/assets/servo.json。
- `npm run space` — 背景跑，管線 〈space 段〉：`limits` → `clearance` → `python -m space space`（動作空間極值與 home，傾斜錐最寬的 z0）→ web/assets/motion_space.json → `space/constrain.py`（把 R1 range 與曲柄 ctrlrange 寫進 stewart.xml）→ `control/envelope.py`（平衡器在 home 每顆球的傾斜上限，繞球的樞軸，認證）寫進 motion_space.json 的 home.balance。build 之後必跑。接觸檢查 `evals/contacts.py` 是按需工具：`sh tools/run.sh 2 uv run python -m evals.contacts`。
- `npm run limits` — ~15 s（`python -m space limits`）：每個關節單獨掃出幾何極限，加上 A、R3 的夥伴範圍（1.5 mm 間隙）→ web/assets/joint_limits.json（過期會被拒用）。
- `npm run clearance` — 背景跑：每個相對自由度 2 的零件對的二維間隙表（兩關節角的四分樹）→ web/assets/clearance.npz（FAST 牆與網格測試的第一個證明；主機的引擎與 space 搜尋要它，過期或沒有就拒絕）。簽章（輸入、`space/clearstamp.py` 的 VERSION、庫版本；不含程式雜湊，#352）沒變就保留舊檔、秒回；要重做就刪檔。建表算出的結果變了（`tests/test_clearstamp.py` 用一個自帶小場景比對，不看原始碼）它的釘才會紅：把 VERSION 加一、跑本指令、重釘。
- `npm run delivery` — 背景跑：模擬機器上量 F5 送達造成的抖動（3 組驅動器時脈 × 16 個 G474 相位）→ web/assets/delivery.json。主機的抖動預算讀它；時序、CAN、驅動器、G474 韌體核心（`firmware/g474/core`）、量測協定、伺服參數或 plant 的檔（stewart.xml、rig.json、servo.json、twin/materials.json）改了要重跑，過期會被拒用。量測所跑的 Python 程式碼不直接算進過期判斷，改用 `host/machine/timing.py` 的 `VERSION`（同 SEARCH 的做法）：`tests/test_delivery_version.py` 跑量測的一個樣本（seed 1、phase 0，約 25 s）對釘住的數字：數字沒動就什麼都不用做；動了且量的東西變了把 VERSION 加一並重跑，只是取樣時刻移動就改釘的數字。
- `npm run lag` — 背景跑（`space` 流程的最後一段）：每顆球在模擬機器上擬合預設的傾斜 lag → web/assets/ball_lag.json（含 provenance）。Balance 讀它；缺或過期時 Balance 拒絕、移動照常。過期只看輸入與擬合協定；擬合的程式改了由部署的 `--repair` 重量。
- `uv run python -m twin.drawing [plate.step] [-o out.pdf]` — 頂板 1:1 切割圖（build 會自動輸出 cad/out/moving_plate.pdf）。

## 動作空間與碰撞

- `npm run reach -- 0,-60,0,0,0,0` — `python -m space reach`，~6 s：從零位直線走向這個姿態：停在哪、被誰擋，再列出從那裡各軸的可行區間；預設是機器的動作空間（操作誤差球，`ERR`），`--no-err` 是設計幾何，`--kinematic` 只算 IK 與表（含誤差的關節餘量）。
- `npm run collide -- 0,0,0,0,0,0` — `python -m space collide`：任意姿態的碰撞報告（零件名、種類、間隙；`cad` = CAD 擺位）。

## 推送閘

- **GitHub merge queue（進 main 的唯一入口）**：commit 後在自己的 checkout 跑 `sh tools/ship.sh`，不必先 rebase、regen 或 lint。它先 rebase 到 origin/main（衝突就中止 rebase、分支還原、列出衝突檔、rc 1，什麼都不 push；本機 lint 因此判的正是佇列會判的那棵樹），再在本機跑 `sh tools/regen.sh && uv run ruff format -q .`（雲端的推送閘已在同一棵樹跑綠就省略；改到的生成檔另成一個 commit `regen: derived files before merge queue`），再以 `jobdesk lint` 判推送閘（雲端已對這組 commit 跑綠就不再跑）——紅了就以 rc 1 退回、什麼都不 push（早期回饋放在本機算力上，GitHub-hosted runs 是有限額度），再以 `jobdesk test` 跑本分支觸及的測試（`uv run python -m source.affected origin/main..HEAD --depth 2` 加全部 node 測試，觸及 G474 時加 `jobdesk fw-test`，整檔都是計時測試的走 `jobdesk timing`；佇列的 required check 只有 lint，分支造成的紅測試只在這裡擋得下；雲端 session 或本分支上一次 ship 已跑綠、之後的改動又碰不到的檔不再跑，見下一條；失敗的檔單獨重跑一次，兩次都紅才退回，紅一次的會被點名）——紅了同樣 rc 1、什麼都不 push，push 分支、開（或沿用）PR 並 `gh pr merge --auto --rebase` 入佇列，印出 PR URL 就結束——不等待、不輪詢，合併由 GitHub 在佇列判完 required check `lint` 後自己做。退出碼：0＝已入佇列；1＝本機退回（在 main 上、detached HEAD、還有未 commit 的變更、沒有比 origin/main 超前的 commit、分支裡有 merge commit、regen 失敗、本機 `jobdesk lint` 失敗、觸及的測試紅）：輸出寫修法，修好、commit、再 ship；75＝GitHub/工具本身出錯（fetch、push、`gh`、`jobdesk`）：再跑一次。`lint` 閘在 GitHub 上只跑一次：入佇列後在佇列 rebased 的 commits 上判（`merge_group`，BASE 是佇列所建的那個 base_sha，範圍檢查看到的正是排隊中的 commits），過了才以 rebase 合併，歷史保持線性；`pull_request` 的同名 job 整個略過，GitHub 立刻把它記為 required check 通過，PR 就入佇列，不占 runner。一組沒過時，GitHub 把沒過的那個 PR 從佇列移除（佇列裡每個 PR 都有自己的臨時分支 `main/pr-N` 先判，各判各的，其餘照常合併；被移除的 PR timeline 寫原因，修好再 ship）。regen/format 不再由佇列在合併時幫忙改：ship 時已生成好就不退；沒生成好由佇列判時退回該 PR，作者修了再 ship。合併後遠端分支自動刪除（`delete_branch_on_merge` 已開），本機刪 worktree 並 `git pull --rebase`。直接 push 進 main 由 repository ruleset 擋下（required PR＋required check `lint`＋merge queue，方法 REBASE；沒有 ruleset 時這段只是約定）。
- **pre-push 守門**（`tools/hooks/pre-push`，`npm ci` 安裝、`npm run bootstrap` 驗它生效；#712）：佇列合併由 GitHub 在伺服器端做，這道 hook 看不到也不必看；它只守手動 `git push` 到 main 的例外情況（ruleset 同時擋下，兩道閘）：推到 origin 所在 repo 的 main 前（用遠端名或直接寫 URL 都算）要 `jobdesk passed lint <commit>` 成立（本機 ledger 有一次 rc=0 的 `jobdesk lint`，tree 與要推的 commit 完全相同）。手動流程＝commit → `jobdesk lint` → push；checkout 裡有別的未提交檔時 tree 永遠對不上，從只含自己 commit 的 worktree 推。main 在 lint 期間動了：`git pull --rebase` 後直接推，不必重跑（#741）——只要要推的 tree 就是 lint 過的 commit 原樣疊到新 main（`git merge-tree` 相同）、且 main 新增的檔與本次改的檔沒有交集；跨檔的語意衝突不在這道檢查內。繞過要寫理由並留紀錄：`SP2_PUSH_UNLINTED="<理由>"`。閘是每個 clone 的 git 設定，兩種情況沒有閘、只靠規則 8（#750）：沒跑過 `npm ci` 的 clone；checkout 在早於閘（69a24473d）的 commit 的 worktree。
- `npm run lint` — 推送閘（rule 8）：ruff（規則集以 `pyproject.toml` 的 `[tool.ruff.lint]` select 為準）+ tsc checkJs（tsconfig.json，three 版本以 `package.json` 為準）都零命中，basedpyright 1.31 basic（`uv run --group rl`：rl 群組算 lint 的一部分，乾淨 checkout 第一次會裝，約 1 GB）相對 `.basedpyright/baseline.json` 無新增（整個 repo 20 s（閒）至 57 s（負載 7）、1.6 GB，所以預設只查自 origin/main 分岔點以來改到的 .py（1–3 s）；`npm run lint:all` 查全部：sweep 前、改了別檔呼叫的簽名後）；各步計時。baseline 只在修掉命中後 `uv run basedpyright --writebaseline` 縮小，不為新命中而擴大。
  - **`.hwc-web`**：lint.sh 每次把 `.hwc-web`（gitignored）連到 `uv run hwc path web`——tsc 靠它解析頁面的 `hwc/…` import，所以**單獨跑 `npx tsc` 之前要先跑過一次 lint（或自己 `ln -sfn "$(uv run hwc path web)" .hwc-web`）**；升了 pin 後連結跟著指到新的 site-packages。
- **測試與推送閘先在雲端判完，本機只收線**（`source/cloudgreen.py`；判決存在 git 分支，格式見 `source/cloudverdict.py`）：
  1. 機器：在 k 個雲端 session（4 核、15 GB；通常 8 台）各跑 `sh tools/cloud-runner.sh start serve`，再重複 `sh tools/cloud-runner.sh wait` 直到印出 `ENDED`，最後 `sh tools/cloud-runner.sh report`。機器不必編號，隨時可加、可少：先問的先判，每分鐘看一次 `cloud/gate`，1800 秒（`IDLE_S`）沒人問就自己結束。還有別的工作的機器，在兩件工作之間跑 `sh tools/cloud-runner.sh judge`：判完現在問的才回來；沒人問，或每個 share 都有機器，就立刻以 1 結束。問了兩小時（`GIVE_UP_S`）還沒判完的，機器不再接手：要就再 `ask` 一次。
  2. 問：commit 後在分支的 checkout 跑 `uv run python -m source.cloudgreen ask [--machines 8]`。它 push 分支，把還沒綠的受影響測試、全部 node 測試與推送閘切成 share，寫進 `cloud/gate`，印出預估秒數。機器搶 share（誰先建出 `cloud/green-<分支>-<commit 前 9 碼>-<share>` 就是誰的），越後面的 share 越小；過期沒交的由別台接手；同分支問了新 commit，舊的那次立刻中止。
  3. 看：`uv run python -m source.cloudgreen status`：判了多少、哪些紅（附最後輸出）、缺什麼、從 ask 到最後一份判決幾秒。退出碼 0 全綠、1 有紅、3 還沒完、4 連不上 origin。
  4. `sh tools/ship.sh`：推送閘在雲端對同一組 commit 跑綠就不再跑 `jobdesk lint`（main 往前走不影響，佇列會在 rebase 後的樹上再判；疊在另一分支上判的，等下面那支原樣進了 main 仍算數；分支的 commit 內容或訊息變了就重跑）。測試只剩這些要跑：最近一次跑紅的（之前在別的 commit 跑綠也不算）、雲端略過的（只有 macOS 能跑，按名字只跑那幾個：`<檔>::<測試>`）、計時測試，以及被測 commit 之後改動碰得到的（同一套選測，見下一條；node 測試由 `source/pages.py` 選：`web/`、node 套件或跑法變了就全部，其餘只選原始碼裡寫到該路徑的）。rebase 後程式碼相同就不必重跑。推送閘若正是在這棵樹上跑綠的，ship 連生成檔與格式也不重做（閘已驗過；新 worktree 第一次載入套件，macOS 逐個檢查，要 49 秒）。ship 自己跑綠的檔照同一條規則保留（`refs/ship-green/<分支>/gate`，只在本機，分支刪掉後清除）：被一個紅檔退回後再 ship，只重跑新改動碰得到的檔。
  - 切法（`source/cloudplan.py`）：60 秒以上的檔依每個測試上次的秒數拆開，共用 fixture 的測試放在一起；拆開不划算的不拆，node 測試檔一律不拆。拆開的檔要同一個 commit 上每個測試都跑過且通過才算綠。秒數與記憶體來自判決本身，`ask` 每次收進 `cloud/gate` 的 `seconds.json`，不必手動維護；已刪除的分支，其判決由 `ask` 收完秒數後刪掉。
  - 單次：`sh tools/cloud-runner.sh start shard <分支> <i>/<k>`（或 `lint`）跑一份不經 ask 的 share；`start cmd <分支> <名稱> '<指令>'` 跑任意指令，輸出推到 `review/run-<名稱>`。
- **升 hwc 的 pin**（hw-console 是公開 repo（組織 max-physical-lab），lane 機器與 CI 以 git rev 免憑證安裝，rev 釘在 pyproject 的 `[tool.uv.sources]`；main 上不准 path source，`tests/test_repo_rules.py` 驗）：① 在 `~/project/max-physical-lab/hw-console` 改完、過它自己的閘（ruff、basedpyright、pytest、`npm ci && node --test tests/*.test.mjs`）→ commit＋push 到它的 main；② 本 repo `uv lock --upgrade-package hwc`（或把 pyproject 的 rev 改成新的 main sha 再 `uv lock`）；③ 跑本 repo 的閘（lint、`test:changed`、repo_rules）——lock 只動 hwc 時 `source/depchange.py` 只選宣告 `SELECTED_BY = ("hwc-dependency",)` 的測試（`test_web_fk`、`test_web_scene`、`test_repo_rules`）；④ commit＋`sh tools/ship.sh` 本 repo。
- `npm run test:changed [-- <base | a..b> [路徑…] [--depth n]]` — 手動範圍檢查（`tools/test-changed.sh`；同一選集由 `tools/ship.sh` 在送佇列前以一檔一任務跑，紅就退回）：node --test 全部（`tools/node-test.sh`）+ 與 diff 距離 ≤ 2 的 pytest 檔（`source/affected.py` DEPTH 2：改到的測試檔、import 或用字串點名改動檔的測試檔、再加上 import 那些檔的測試檔——路徑、檔名、`-m` 模組、node 腳本連同它的 ES import、conftest fixture、刪掉的模組；conftest 改了＝全部；pyproject/uv.lock 看改了什麼（`source/depchange.py`）：鎖檔裡新增、移除、換版本或換來源的套件，選 import 它的測試檔；第三方 import 是到 `pkg:<名>` 的邊，視同「import 它的那個模組改了」；`sp2-daemon`（`rtcore/`、`deploy/rtcore-inputs.txt` 列的檔）與 G474 核心（`firmware/g474/core/` 等）的原始碼也一樣，視同測試用來開模擬機的那些模組改了（`BUILDS`，#1925）；`hwc` 另算 `web/*.js|mjs|html`；ruff/pyright 等 lint 設定只跑冒煙組（`tests/test_repo_rules.py`）；pytest 設定、requires-python、鎖檔標頭、認不得的區段＝全部；重建過的 web/assets 依上次通過時的雜湊算改動）。預設 base = 與 origin/main 的分岔點（含未 commit 與未追蹤檔），`a..b` 看某次合併帶進什麼；`--depth -1 --why` 列整個可達範圍與距離（閉包很寬，所以關卡只跑距離 2；`--depth 1` 只跑直接依賴者。檔數隨測試增減，量法：`uv run python -m source.affected HEAD core/units.py --depth 2 | wc -l`（`--depth 1` 同理）；夜間全測仍跑全部）。pytest 跑預設層（`-m 'not slow'`；slow 層＝在推送閘單次 call ≥ 15 s 的測試，只標實際量過的檔，註解寫量測值）；載入機台模型的檔（`--heavy`）走 `tools/run.sh`／lane，其餘直接跑。掃全 repo 的檢查在檔頭宣告 `SELECTED_BY = (glob, …)`（`tests/test_declared_scans.py` 驗）。
  - 大選集由 jobdesk 分檔排程。整包 `jobdesk run -- npm run test:changed` 若只有一個 worker 且選到超過 8 檔，會退回並印出可直接貼上的完整指令，使用當次選出的檔案。該指令會跑需要的 G474 測試，並在測試與資產檢查全過後才記錄為已驗證。
- **CI（GitHub Actions，`.github/workflows/tests.yml`）**：每晚 02:00（台北）一台 GitHub hosted arm64 runner 跑預設層加 slow 層整套（不 fan-out、不選測）加 node 測試與 G474 C unit tests；不再每次 push 都跑（12-22：每次約 19 分鐘、一天約 66 次，佔組織 hosted 分鐘一半以上；組織 12-03 曾因 Actions 用量被 flag）。合併前的檢查是 jobdesk 上的 `jobdesk test`／`test:changed`。產物用公開 release `products`（每六小時發布），只配它新鮮的 commit（#1851）：對 main 的 HEAD 新鮮就測 HEAD；否則改測該產物所屬的 commit（產物檔名帶它，到那個 commit 再判一次），整套照跑，run 最後以「main HEAD not swept（不是測試失敗）」的 error 收紅，寫明落後幾個 commit；兩者都不新鮮就不跑 pytest，以「產物缺失（不是測試失敗）」的 error 結束，node 與 G474 測試照跑。只有 Mac 能判定的檔（`.jobdesk.toml` 的 darwin 規則）每晚 03:30 在 felix 的 self-hosted runner 跑（`jobdesk ci-mac`，報告留在該 checkout；產物先驗過對該 commit 新鮮：felix main 的副本、felix 保留的整套與部署建置、公開 release，都不新鮮就不送件。Felix 退出運算池時送件會立即失敗。沒有報告＝缺覆蓋，以「Mac-only coverage missing（不是測試失敗）」的 error 結束，和測試失敗分開；日報列出兩台 jobdesk 紀錄裡最新一次 ci-mac，超過 30 小時沒有結果就列為第一條 FINDING（#1852）。補測：在 oscar 的 checkout `npm run bootstrap` 後 `jobdesk ci-mac`）（#838：felix 同時驅動實機）。失敗名單在 `pytest` check run（junit）；`gh run list --status failure` 列紅。
- `npm test` — 全套：pytest -m ''（含 slow 層）-n auto + node --test（`tools/node-test.sh`：帶 hwc 的 resolver hook）。不跑，除非使用者要求（CLAUDE.md §4）。

## 球的測試

球的控制怎麼測只有這一套，模擬與實機同一張分級表、同一個裁判。分級表與及格線：`control/balltests.py`（G：目標點換位置；H：機器自己推球，推完要回到中央；F：目標點沿著路線一直走）。一次測試＝級數＋種子，同一個種子在每台機器上是同一串指令，由主機的 tick 照自己的時鐘下。

- **爬級**：`uv run python -m evals.balltests G`（或 `H`、`F`；都不寫就全部），每級跑到全過才往上，第一個有失敗的級停下，印一行 `G4` 和第一次失敗（哪一次、第幾秒、出去多遠、當時速度、盤面傾角與落後）。模擬每級 20 次；`--hub real`（經 `jobdesk real`）或 `--hub sim` 每級 3 次，每次錄成 `<record>-<級>-<種子>`。`--from 3 --to 5` 只跑一段，`--runs N`、`--ctl k=v,…` 調整。模擬會爬兩次、各印一行：先用主機認得的球（這一行決定哪一級能上實機），再每個種子換一顆主機不認識的球（這一行只回答「是不是什麼球都行」，不擋任何事；失敗會寫出那顆球的大小、重量、k、開始滾動的角度）。只要其中一種就寫 `--truth tennis` 或 `--truth rand`。一級分給幾台機器跑：`uv run python -m evals.balltests G4 --seeds 0-4 > g4-0-4.jsonl` 只跑這幾個種子，每次一行 json（`ok` 過、`void` 無效、`truth` 盤上是哪顆球）。
- **單一次**：`uv run python -m host.client --hub sim mode balance --test G4 --seed 2 --record NAME`。
- **H 怎麼推**：方向由種子決定。球先帶到離中央一段距離處停穩，平台把它加速到該級的速度送過中央；過中央那一刻起控制律只剩回授，就像球剛被推了一下。每次給的速度以影像量到的為準，給得太少這次無效。推球走控制律本身的傾角、傾角速度與護欄限制，沒有另一條通往平台的路。
- **一次的三段**：開始（球先回到中央，停穩 0.5 s 才起算，最多等 10 s）、測試本身 24 s、結束（球帶回中央，停在平的盤上）。
- **F 的路線**（`control/reference.py`）：從中央由小長到全尺寸，最後縮回中央停下（各 3 s；找極限的 F14–F17 各 6 s，短了會先敗在長大的那一段，量不到全尺寸的一圈，#1987）；種子把整條路線轉一個方向（推球時還決定往哪推）。F1–F6 一圈一圈照走；F7 起更快、更遠，再來是走到一半的處理，每 4 秒一次：F9 換到另一條路線、F10 停下再走、F11 原路折回、F12 推離路線；F13 起逼近盤面的上限，最上面幾級是刻意留著會失敗的（各級為什麼是這個速度、目前敗在哪：[balance-limits〈路線跟隨〉](balance-limits.md#路線跟隨460evalsballtests-f)）。路線出了 100 mm，或要的傾角超過盤面能傾的，開始前就拒絕並印出數字；要盤面轉得比控制律准的還快不拒絕，球會落後，由判定來說。
- **判定**：碰護欄一次就失敗。影像看到球的時間不到 95 % 是無效，重跑並計數，不算過也不算敗。沒過的一次，若失敗那一段裡有半秒相機少給了 0.1 s 以上的影格（一個洞，或一路稀疏；沒有球的影格也算影格），也是無效：要看的是相機。碰護欄與離路線最遠：看之前 1.5 s；沒守住的點、沒推回來的球：看那個指令到下一個指令。F 另看球離路線的距離：整段的均方根 ≤ 15 mm、最大 ≤ 40 mm；球比路線晚幾毫秒照記，不判。F12 的推和 H 的推同一套判法，只是回到路線上而不是中央。F 另有一個總數字：球繞圓圈多快時，均方根還在 5 mm、10 mm 以內（只看純圓圈的級，兩級之間內插；碰護欄的一次算超過）。
- **讀回**：`uv run python -m bench.ballrun 'NAME*' -o DIR`：用錄影自己的影像位置重判一次（`test`），附每一步的到點、過衝、穩定時間（G）、每次推的球速、最遠、回來的時間（H）或球離路線多遠、晚多久（F），以及「要求的位置對球的位置」圖；F 再加一張俯視的路線圖（`path.png`），球的軌跡疊在上面。

## 球平衡與錄製

報告與錄製的預設輸出在 `<state>` 下：`<state>` = `core/paths.py` 的 `state_dir()`，未設 `SP2_STATE_DIR` 時為 `design/out/`（`-o` 可覆寫）。**校準檔唯一位置 = `<state>/calibration.json`**（`core/paths.py` `calibration_path()`；`SP2_CALIBRATION=<path>` 可整檔覆寫）；其他文件只引用此條，不重述路徑。常駐服務（launchd）設 `SP2_STATE_DIR=~/sp2-state`，寫進 state；felix 的 lane 作業不設它，寫在 worktree 的 `design/out/`，`-o` 由 `tools/run.sh` 拷回 `design/out/<機器>/<短 ref>/`。

- `uv run python -m evals.validate` — 背景跑（~30 s）：球平衡 plant（MuJoCo + 擬合伺服 + 球）對剛體模型（`mech/rigid.py`）與解析解的驗證 → `<state>/balance/`（數據與圖）。
- `uv run python -m evals.sensing` — ~5 s：相機（壓克力折射、遮擋、延遲）+ Kalman 濾波器開迴路對真值 → `<state>/balance/`（sensing.json、png）。
- `uv run python -m evals.scenarios` — 背景跑（~1 min）：平衡器對五種擾動（偏置、彈指、推、落下、水平誤差）× 兩種球 → `<state>/balance/`（scenarios.json、balance-scenarios.png）。
- `jobdesk run --why "蒙地卡羅驗證" -- uv run python -m evals.montecarlo -n 200` — 背景送件：隨機擾動 × 延遲 × 雜訊 × 水平誤差 → `<state>/balance/`（montecarlo.json、balance-montecarlo.png）。
- `jobdesk run --why "<為什麼>" -c 2 -m 2.5 -- uv run python -m evals.servedbalance [--cases a,b,c,d,e] [--seeds 4] [--shard i/k]` — 每趟約 1 分鐘：這份 checkout 的主機、守護程式與模擬板一起跑平衡，從 REAL 12-24 的起始球位開始；每趟一行、每案例一行（成功率、安定時間、rms、最大誤差、擺動、tube 出界）。改控制律或守護程式時用它判斷，前面幾個都不含守護程式。
- `uv run python -m evals.balltests` — 球的測試，見上節 → `<state>/balltests/balltests.json`。
- `uv run python -m evals.fidelity` — ~1 min：高速撞擊的保真度（剛性面與頂板上的 e、接觸時間、深度對解析解與 Hertz；腿、連桿、底座被撞到）→ `<state>/balance/`（impact.json）。
- **錄製（任一機器，經 hub）**：control 頁的 Recorder 視窗（Components → Monitor），或 `uv run python -m host.client --hub sim rec start [--name N]` … `rec end`（任何模式下的整段 session，≤ 120 s；實機驅動器 on 時沒有明確錄製就自動錄，每 120 s 一段，`rec start` 會接手），`runs list`／`runs delete NAME`；一包 = tape＋回放文件＋manifest（architecture〈Session 錄製與錄製目錄〉）。
- **找紀錄**（在 felix；另一份拷貝加 `--root DIR`）：`SP2_STATE_DIR=~/sp2-state uv run python -m bench.catalog [--commit X] [--fw N] [--machine real|emu] [--who S] [--text 球或目的] [--since YYYY-MM-DD] [--json]`：每條 tape 與線路紀錄一列，目的與球取自 `windows.jsonl` 與 agentbench 索引，沒記的就是沒有。一筆都沒找到時，stderr 說明讀到的每份副本完整到幾點，之後的它不知道。
- `uv run python -m evals.record [golf/flick …]` — 背景跑（每個 ~3 s）：平衡情境錄成回放檔 → `<state>/runs/`（/replay.html 播放）。

## 伺服器、預覽、CAD 更新

- `npm run serve` — host/server.py：web/ + /ws（即時模擬機器，control 頁用）+ /api/（頁面的碰撞報告、單關節、agent 頁的模擬：host/tools/inspect.py、host/session/simulate.py）+ /runs/（錄製）。`-- --machine emu|real:<dev>`（預設 emu）見 CLAUDE.md；這個行程擁有機器（host/served/reallive.py）。
- **即時 twin**：felix 的 `com.stewart2.sim`（:8730，見 [`entrypoints.md`](entrypoints.md)）；`hwc.serve.access` 放行 loopback 與 `SP2_ALLOW`，其他裝置否則 403。
- **預覽**：預覽伺服器：`uv run python -m host.server 8710 --camera emu`（port 8710），驗完就停。伺服器啟動就建好即時 session；沒頁面或使用者按 Pause 時停住（~0 CPU，`hwc.serve.gate`）；重啟一律冷開機。web/ 送 `Cache-Control: no-cache`，改完 JS 重新整理即生效；改了 `host/`、`space/`、`plant/` 的 Python 要重啟伺服器。使用者頁在 `/control.html`，錄製的模擬在 `/replay.html`。
- 內建瀏覽器的截圖**常常落後一幀**：操作後等 ~1.5 s 再截；如果左下狀態列顯示的還是舊 pose，就再截一次。`twin.setPose`／`twin.inspect` 問主機，要 `await`（答完才畫）。Viewer 平時沒有 rAF 迴圈，每次 API 呼叫完會自己 render；只有模擬播放（`twin.simulate`、`?sim=`）時跑 rAF，`twin.stopSim()` 停止。
- **辨識零件**：`twin.colorize('legs/leg_0', 0.15)` 給每個零件不同色並回傳 legend，搭配 `twin.view(az, el, dist, [x,y,z])` 對準關節近拍。
- **CAD 更新時**：使用者重新匯出到 `cad/simplified.step` → build → space（關節表、動作空間、MJCF 極限都依 CAD）。如果分類規則失敗（體積指紋或子組件名變了），先渲染確認新零件是什麼，再改 `twin/catalog.py` 的規則表，最後跑測試並截圖存檔。
- 相機（或其他配件）更新時：使用者連同一個主 CAD body（目前是 center_ring）重新匯出到 `cad/camera.step`；對位檢查不過就是座標系不同，請使用者重匯，不要在程式裡補偏移。
- 新增零件類型：在 `catalog.py` 加規則與命名 → 如果它屬於運動鏈，再決定它歸哪個剛體（`rig.py` 的 `BODIES` 依名稱前綴歸屬）→ 補測試。

## Playground 效能（`tools/pgperf.mjs`、`tools/pgperf.js`，2026-10-29）

- **量法**：`node tools/pgperf.mjs http://100.118.39.104:<port>/control.html [--size 1470x956] [--dpr 2] [--mode script|none|balance…] [--seconds 6] [--query 'pr=1.5'] [--profile] [--skip <regexp of fboN:WxH>]`——oscar 上起一個**獨立的 headless Chrome**（自己的 profile、真 GPU＝ANGLE/Metal、不被遮蔽節流；Claude 桌面的內建瀏覽器窗格在 session 沒開著時 rAF 被降到 1 Hz，量不準），腳本在頁面第一行 JS 前注入（`tools/pgperf.js`，也可貼進 console 用 `pgperf()`），把機器開到 Script／sway 迴圈（固定負載），量：rAF 間隔 p50/p90/p99/max、頁面 rAF callback 的 JS 時間、draw call 與三角形（`drawElements`/`drawArrays`/instanced 包裝，依 `fbo:viewport` 分 pass）、**GPU 時間**（`EXT_disjoint_timer_query_webgl2`，每個動畫幀一個 query）、ws 位元組（頁面自己的 socket）、DOM 變動、heap、各 Chrome process 的 CPU（`ps` cputime 差）、整機 GPU 使用率（`ioreg`，噪音大）。oscar 是使用者在用的筆電：**同一組 A/B 交錯跑 5 輪取中位數**，別看單次。
- **瓶頸（量到的，1470×956@DPR2、頁面開著動）**：① 三角形——模型 1.33 M，其中軸承 705 k（180 個 608 軸承各 10 464 面）；幽靈（目標機，半透明、無陰影）再畫 0.96 M；主 pass 2.30 M＋陰影 pass 0.7 M ≈ 3.0–3.8 M 面／render、~100–120 M 面／s。② 像素——4× MSAA half-float 目標＋深度解析＋AO＋合成，5.6 M 像素下單是這條就 ~20 ms。③ 其餘不是主因：ws 位元組（fresh session 2.7 kB／frame；live session 9.9 kB 是 `sim.disturb.events` 歷史 4.9 kB＋`ret` 1.2 kB 每幀重送）、DOM（~2 k 變動／s，已去重）、圖表（一幀一次，不顯示的不畫）。
- **修法（hwc，`hwc/web/shared/simplify.js`）**：載入時用 meshoptimizer（WASM，CDN）簡化每個零件（`boot({simplify: 0.003})`，誤差＝零件尺寸的 0.3 %，608 軸承 0.07 mm；法線當屬性、保平滑；`viewer.load` 原地換 geometry，名稱／材質／擺位不動；函式庫載不到＝照原樣畫）：模型 1.33 M→0.78 M 面（hwc 29e554e：法線權重 3＋Regularize，hw-console #9）；#488 起頁面不再於載入時簡化：`npm run display`（`twin/display.py`）以同一個 hwc simplifier、同一綁定（0.003，`twin/displayterms.py`）烘成 web/assets/model_display.glb，control／monitor／replay 直接載入它（綁定名只在 `web/shared/boot.js` 的 `DISPLAY_MODEL`）；agent 讀 model.glb 原樣。幽靈（`web/control/ghost.js`）畫顯示模型的幾何，不再另以 1.2 % 簡化（移除後幽靈每幀約多 0.26 M 面，見 pitfalls）。`viewer.js`：互動頁（`coalesce`）像素預算 3.2 M（`pixelRatio = min(DPR, max(1, √(3.2e6/(W·H))))`；1470×956 得 1.5）、場景目標 2× MSAA；agent 頁不動（擷圖要精確）。`?pr=`、`?msaa=` 可覆蓋。
- **歸因實驗**（`--skip`，1024×768、3 輪中位數、改前）：跳過陰影 pass 的 draw＝GPU 時間不變（15.1→16.3 ms，陰影便宜）；跳過主場景 pass＝15.1→7.1 ms；DPR 1＝9.5；`?ao=0`＝10.2；改後 1470×956：pr 2/MSAA4 19.7 ms、pr 1.5＝12.1、pr 1.5＋MSAA2＝9.0、pr 1＝9.4（下限＝三角形與 CPU 提交）。
- **前後（中位數，n＝4–5，同機同場景、與 hw-console main c2ed018 合併後的 viewer；before＝origin/main 的拋棄式 server :8731，after＝本分支 :8732；量測前先殺掉殘留的 headless Chrome——被中斷的舊 harness 留下的頁面會持續連著 server 畫圖，把 GPU 吃掉）**：

| | before 1024×768 | after 1024×768 | before 1470×956 | after 1470×956 |
|---|---|---|---|---|
| rAF fps／p50／p90／p99／max (ms) | 56.7／16.7／16.7／33.4／33.4 | 59.9／16.7／16.7／16.8／16.8 | 37.4／33.3／33.4／50.1／66.7 | 59.9／16.7／16.7／16.8／16.8 |
| renders／s | 46.2 | 47.7 | 30.2 | 49.1 |
| draw calls／s | 11 033 | 11 484 | 8 746 | 13 270 |
| 三角形 M／s（M／render） | 139（3.0） | 46（0.97） | 107（3.6） | 54（1.11） |
| GPU ms／render | 13.2 | 8.3 | 22.8 | 9.1 |
| GPU 忙碌 ms／s | 609 | 387 | 693 | 443 |
| JS heap MB | 127 | 100 | 133 | 118 |
| renderer／GPU process CPU % | 33／35 | 29／32 | 61／48 | 48／41 |
| rAF 內 JS ms／s | 126 | 102 | 339 | 229 |
| ws（fresh session） | 2.7 kB × 53／s | 同 | 同 | 同 |

- **沒修的**：① 1470×956 的 CPU 側仍重（renderer 48 %，rAF 內 JS ~230 ms／s；`--profile`：three 的 draw 提交＋圖表＋`batch.intact` 各數 %；240 draw／render，下一個槓桿＝把非批次的身體合併或實例化、陰影 pass 的 draw 數）。② 相機窗格（眼睛視角）每幀再畫一次模型（現 0.15 M 面）。③ live session 的 ws 幀 9.9 kB（disturb 歷史每幀重送；改成只送變動需要 hello／版本號，動 host 與頁面，沒做）。④ 3.2 M 預算與 0.3 %／1.2 % 是量出來的取捨，不是極限。

## 校準模組 CLI（`host/cal/`）

動詞表（`host/contract/verbtable.py`）之外的 `python -m` 入口，逐一分類。「碰機器」＝開序列埠或驅動馬達；「寫校準」＝經 `CalStore` 寫 `calibration.json`。`calrun.*` 動詞在 hub 內執行，寫入前要求租約與 `expect_rev`。

| 模組 | 做什麼 | 碰機器？ | 寫校準？ | 由哪個動詞涵蓋 |
|---|---|---|---|---|
| `calcli` | 校準檔：`status`／`history`／`diff`／`bench` 唯讀；`restore`（需 `--expect-rev`）、`restamp`、`trim-discard`、`adopt` 寫入 | 否（寫入經 `CalStore`；hub 持有該校準檔時拒絕，見下段） | 是 | `restore` → `calrun.restore`（hub 內、馬達關閉時）；其餘無 |
| `boardcal` | 相機資料離線擬合：`lens`（內參）、`turns`（只報告）、`selfcal`（零位、相機、板子） | 否（讀 camd 錄製檔） | `lens`、`selfcal` | `calrun.fit`（job：lens／selfcal）；錄製用 `calrun.lens.record`、`calrun.record`；停止 job 或 lens 錄製 `calrun.job.stop` |
| `boardhome` | 單張靜止影格 → 各曲柄真角度（離線讀取） | 否 | 否（只讀 store） | 無。實機校正用 `cal vision-apply`，步驟見 [bring-up](bringup.md) §4.2 |
| `skipwatch` | 跳齒監看基線（`baseline`，離線擬合） | 否 | 是（`board.model`，`expect_rev`） | `calrun.fit`（job：baseline）；即時監看 `calrun.skip.watch` |
| `stickerfit` | 用校正板錄製資料量出每張貼紙在平台上的位置 | 否 | `--write` 寫入 `stickers` | `cal fit stickers RECS`。工作完成後依狀態提示，在六軸卸電時用 `jobdesk deploy real <目前部署的 SHA>` 啟動新 session。`cal status` 確認套用版本與存檔版本一致後再拆板，接著用 `cal vision-measure` 驗證貼紙量測。 |
| `legmap_pose` | 平台腿映射的探測姿態與指派（純函式；`__main__` 只搜尋） | 否 | 否 | 無（`ident` 的 legmap 步驟與 `calrun.record` 的 legmap 段呼叫它） |

寫入的防護：hub 取得序列埠時（`CalStore.claim_serial`，在 flock 鎖內）於校準檔旁寫入標記 `<校準檔>.held`，內容與 `core/owner.py` 的序列埠便條相同（pid、label、device、since、started＝程序啟動時間、token＝這次 claim 的唯一值、git）；claim 回傳 token，放埠時必帶它：`CalStore.release_serial(token)` 只移除 token 相符的標記與便條，因此較新的 claim 不會被較舊 claim 的釋放誤刪。所有 `CalStore` 寫入（`update`、`adopt`、`begin`／`commit` 等）在鎖內讀**被寫之檔**旁的標記：標記指向存活的他人（`owner.alive`：pid 為正整數、程序存在、且啟動時間與便條的 `started` 相符（±1 s）；pid 被後來的程序重用，啟動時間不同即視為已死；判準不比較牆鐘，時鐘回撥不影響），即以 `Conflict`（kind `held`）拒絕，不寫入；無標記、或標記的程序已死（hub 崩潰），即放行。標記無法讀取或損毀（或 pid 非正整數、`started` 非數字）時，若串列埠便條（`owner.SERIAL.read`）無存活持有者，即視為陳舊標記：刪除，於 stderr 寫一行（路徑與內容前 200 字），再放行；便條存活則拒絕，指名標記路徑與持有者。依據：便條與標記只在此鎖內寫，皆 tmp+replace，便條先寫、後放；損毀的標記加上無存活便條，即表示沒有 hub 持有此校準。允許的寫入者只有兩種：標記 pid 為自己（hub 行程本身），與 hub 啟動的擬合／驗證 job（`caljobs.Job.start` 設 `SP2_CAL_HUB`＝hub pid）。判準只看被寫的檔，與寫入者的環境變數無關：以 `--path` 指向 hub 的檔即受保護，`calcli bench` 的暫存副本與其他校準檔不受影響。claim 寫標記失敗時，claim 的便條與暫存檔一併撤回（同一把鎖內，經 `_release_locked`）。hub 的 session 交換（`RealLive.swap`）：relink 的 halt 檢查與 adopt 同在鎖內；demote 的換 session、放埠、建立並啟動新 relink 同在鎖內；shutdown 在鎖內設 `_closed` 並 halt 所有 relink，鎖外 stop companions，鎖內 close 並放埠（close 拋例外仍經 finally 放埠）；任何 join 都不在鎖內做。放埠不拋 `Conflict`：鎖等待 0.5 s（`RELEASE_WAIT`），逾時或失敗者留在 `pending_release`（記 stderr），下一次嘗試前與 shutdown 時重試。`claim_serial` 與寫入同在鎖內，因此一次寫入要嘛先於 claim 落地（hub 讀到新 rev），要嘛被拒絕。`SP2_CAL_HUB` 是程序慣例而非安全邊界：它防止誤操作，不防惡意程序刻意偽造。會替換內容的寫入（`restore`、`lens`、`selfcal`、`skipwatch baseline`）另必帶讀到的 rev；只改自己鍵的（`restamp`、`trim-discard`）在鎖內讀當下內容；`adopt` 收進整個檔，以審核時的 sha256 為條件（`read_with_digest` → `adopt(expect_digest=…)`），變了即拒絕。
