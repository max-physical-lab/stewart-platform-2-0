# 07 P4 執行章：一種錄製格式與回放、felix 部署收斂、刪孤兒、文件重寫

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：本章 §8 是環境檔、端點與部署指令的**唯一規格**（00-R21）；camd 綁 loopback（10-C13）；plist 一律 `KeepAlive{SuccessfulExit=false}`、real 的 `ThrottleInterval` 30（00-R17）；P4.2c 不再 `git worktree move`（00-R28）；新增 P4.2e 收割 stamp-day lane 的 assets（13 §A11）；P4.3b／P4.3d 移到 P3.5 之前（00-R13）；每服務 symlink 的版本不變式與 U16（00-R15）；進入點註冊表初值在 11 §2.O（00-R25）。

> 基準：oscar `main` = `3ba6e417`（`git describe` 為 `archive/rl-round1/main-docs-742-g3ba6e4174bd5`）；felix main checkout `7fb8fb62`；felix `~/deploy/sp2-live` = `56a18328`（`git describe` 為 `…-434-g56a1832898bc`）。hw-console `950c360`（等於本 repo `pyproject.toml:100` 的 pin）。
> 本階段**代碼唯讀**：本章只寫要做什麼，沒有改任何程式、沒有跑測試或建置；felix 上只執行 `ls`、`cat`、`head`、`launchctl list`、`git describe`／`log`、`which`、`df`。
> 證據標記：**〔✔〕**＝本次寫章時重新讀碼或在 felix 唯讀查證；**〔◇〕**＝沿用設計稿的 felix 量測，本次未重驗（實作者動工前先重跑一次，指令寫在該項）。
> 語言規則：說明用繁體中文；識別字、路徑、指令維持原文。

---

## 1. 目標

1. **一種原始錄製格式 `sp2.tape/1`**（JSONL，沿用現有 legs tape 的容器），成為所有「實機／emu／腿台架」run 的唯一原始紀錄；`hwc.run/1` 只當回放頁的**衍生檔**，由 `host/tapes/tape_export.py`（實機）與 `host/record.py`（sim）產生。
2. **一份分析定義 `host/tapes/tapestat.py`**：delay／rms／bias、指令雜湊、重播血統（`cmd_root`）、`lossy` 判斷各只有一份；`gap`、`frf`、`replay`、engine 都引它。
3. **回放頁能看所有種類的 run**（`web/replay/kinds.js` 註冊表）並能用 `?vs=` 並排比較兩份錄製。
4. **felix 部署由 repo 管理**：一個狀態目錄 `~/sp2-state`、一份端點表 `deploy/endpoints.json`、launchd 範本、`deploy-felix.sh`（含「驅動器開著就不准部署 real」的閘）、`backup.sh`、`GET /api/deploy`、`host.server --check`；`~/tmp/sp2` 與臨時 worktree 退役。
5. **刪孤兒**：repo 內零引用的檔、`legs.record`／`runstat` 過渡 shim、oscar 上已合併的 worktree、felix 上已過期的 worktree／plist／暫存（felix 上的永久刪除只在使用者在聊天中明確同意後做）。
6. **文件只留規則與指標**：重寫 `docs/entrypoints.md`、更新 `CLAUDE.md`／`README.md`／`docs/{architecture,bringup,workflow,compute}.md`，新增 `docs/deploy.md`；數字（closure 檔數、曲柄長度）不寫進散文，改指向產生它的程式或資料檔。
7. **bench 衛生**（獨立、無相依）：`lab` 預設埠、`jog_http` 的 Host／Origin／Content-Type 守衛、`stop_all` 逐顆煞車、四個 CLI 的 `try/finally`。

## 2. 範圍／不做

| 做 | 不做（原因） |
|---|---|
| `host/paths.py`、`deploy/endpoints.json`、`deploy/*`、`host/{preflight,deployinfo,deploygate,tape,tapeout,tapestat,tape_export}.py`、`tools/sp2migrate.py`、`web/replay/{kinds,compare}.js`、hw-console 的原子寫入／索引修補 | 不改 **159 檔簽章 closure** 內任何檔（`tools/closure-guard.py`；〔✔〕本次實算 159，見 §6 F5） |
| 把 `host/legs/{record,runstat}.py` 併入 `host/tapes/tape.py`／`tapestat.py`（留一個版本的 re-export shim，P4.5 刪） | 不合併 `host/frf.py` 與 `host/legs/frf.py`（演算法不同；`docs/entrypoints.md:38` 已記；沒有數值 A/B 前不動） |
| 讀舊 tape/0（163 份 felix 真機 tape）時在 reader 正規化 | **不改寫任何舊檔**；不批次轉換成 `hwc.run/1`（使用者挑要看的才轉） |
| `hwc.run` 的**行為**修補（原子寫、索引競態、`?vs=` 不被洗掉） | 不改 `hwc.run/1` schema（凍結，只加不改）；新增的 `meta.kind`、`meta.tape` 屬 free-form `meta` |
| 部署 sim 與（在 P1.10 後）real 的流程與閘 | 不啟用驅動器、不開序列埠、不燒韌體；agent 不傳 `--force-human`（U3）；不碰 `com.butler.stewart`（U10） |
| felix 上**複製**舊資料並驗雜湊、封存到冷藏碟 | 不在使用者同意（U9）前刪 felix 上的 `~/tmp/sp2/*` |
| 用 `tailscale serve` 以外的方式（綁 Tailscale IP＋等位址）對外服務 | 不採 `tailscale serve`：oscar 關了 accept-dns，`*.ts.net` 在 oscar 解析不了（F15） |

## 3. 前置依賴

| 依賴 | 對 P4 的意義 | 沒到時怎麼辦 |
|---|---|---|
| 無（P4.1a、P4.3a、P4.7 可立刻做） | `host/paths.py` 必須在 **P0.1 之前**進 main（讓 `calstore`、P0.7 `calimport` 第一個 commit 就寫 `paths.calibration_path()`） | — |
| P0.1／P0.7（`host/cal/calstore.py`、校準遷移） | `tape.calibration_identity()` 委派給 `calstore.identity()` → `{sha, rev, legacy}`；`~/sp2-state/calibration.json` 由 P0.7 寫 | P0 未到：`calibration_identity()` 用 `hashlib.sha256` 讀 `paths.calibration_path()`，`rev=None`、`legacy=None` |
| P1.1（`Session.view()`） | `/api/deploy.power`、部署閘 2 的 `deploy_pending` | 未到：`power` 缺省，閘只靠 `launchctl` pid＋`/api/deploy` 不可達規則，並在 `docs/deploy.md` 標「P1.1 前 real 部署一律需人在場」 |
| P1.5（`machsel.describe`） | `/api/deploy.machine` 與 `hello.machineInfo` 共用一個函式 | 未到：P4.2a 先建 `machsel.describe()`，P1.5 直接用 |
| P1.7（`--rig`、`host/crankrig/*`） | `sp2-host.sh` 的 `--rig`；tape 的 legs 呼叫端改到 `crankrig` | 未到：`--rig` 只在 `SP2_RIG` 有設時傳；呼叫端先改 `host/legs/*` |
| P1.8（刪 `host/legs/daemon.py`） | P4.5 才能刪 `legs.record` shim；registry test 少一個 service | 未到：shim 留著 |
| P1.10（felix 切換擁有者，**使用者在場**） | P4.4 遷移（舊 daemon 已停，來源檔不再變動）、`install.sh real` | 未到：P4.4、P4.2d 之後的 real 部分不做 |
| P2.1（`makeGhost(ctx,{tint})`） | `compare.js` 的第二個 ghost | 未到：`compare.js` 降級成只疊曲線與 Δ 事實列，ghost 留 TODO 不做 |
| P2.2（`host/shadow/wiretap.py`） | 錄製中的 wire 位元組當 `event:wire` 進 tape | 未到：不寫 `event:wire`；link log 照舊 |
| P1.8（刪 camd `legs_status`，00-R19）、P3.2（camd 服務化）、P3.7 | `LEGSD` 狀態檔耦合移除、camd plist、`skipwatch.LG` 移除 | P1.8 未到：`vision/camd.py` 的 `LEGSD` 用 `paths.state_dir()/ctl/status.txt` 並標 TEMPORARY |

**建議提交序**（一步一個 commit、每個立即 `git push`；`→` 表必須先於、`∥` 表可並行）：
`P4.1a → (P0.1…) ∥ P4.3a ∥ P4.7 → P4.1b → P4.1c → P4.2a → P4.2b → P4.2c[felix] → P4.2d[felix] → P4.3b → P4.3c → P4.3d → P4.3e → P4.3f → (P1.10) → P4.4[felix] → P4.5 → P4.6`。

## 4. 完成定義（全部要同時成立）

1. `git grep -nE '100\.118\.39\.104|100\.79\.106\.79' -- '*.py' '*.sh' '*.mjs' '*.js' lab` 在 `deploy/endpoints.json`、`tests/` 以外命中 **0**（現況 7 個檔、14 行，見 P4.1c）。
2. felix 上 `launchctl list | grep com.stewart2` 只有 `com.stewart2.{sim,real,camd,backup}`（real、camd 視 P1.10／P3.10 進度），沒有 `com.stewart2.twin`；`curl -s http://<felix>:8730/api/deploy | jq -r .sha` 等於 `git rev-parse --short=12 origin/main`（部署當下）。
3. `~/sp2-state/deploy.log` 每次部署有 `phase: live` 一行；`sh deploy/deploy-felix.sh sim <prev-sha>` 回滾實測成功一次。
4. `uv run python -m host.server --check` 在 oscar（sim）15 s 內 exit 0；`--machine real:/dev/null --check` exit 1 且**沒有開序列埠**。
5. `tests/test_real_no_sim_imports.py` 的 `MODULES` 包含 `host.tapes.tape`、`host.tapes.tapeout`、`host.tapes.tapestat`、`host.paths`、`host.deployinfo`、`host.deploygate`、`host.served.realrecord`，且通過。
6. felix 上 163 份舊 tape 複製到 `~/sp2-state/tapes/legacy/`，`MANIFEST.sha256` 全部相符；`tape.read` 讀這 163 份 0 例外、`schema == "sp2.tape/0"`。
7. 在 emu 上 `host.client run excite --record <name>` 同時寫出 tape（`.tape.jsonl.gz`）與 `hwc.run/1` 衍生檔，`document(Run.from_tape(tape))` 與衍生檔位元組相同。
8. 回放頁：10 份既有 sim run 行為不變；一份 `tape-legs` 與一份 emu `script` run 能播；`?run=A&vs=B` 在重新整理後仍在。
9. `git grep -n "host.legs.record\|legs/runstat\|limits_plot\|control/pace\|com.stewart2.twin\|sp2-live\|~/tmp/sp2"` 在 `docs/process/`、`docs/unify-plan/` 之外 **0 命中**。
10. `tests/test_entrypoints.py`、`tests/test_repo_rules.py`（含 `.sh`）、`tests/test_closure_guard.py` 全綠；每個新檔 ≤ 300 行；`closure-guard` 對每個 P4 commit 都是「0 in it」。
11. 合併閘：每個 commit 都過 `npm run lint` 與 `npm run test:changed`（重運算經 `sh tools/run.sh` 在 felix）。

## 5. 全域約束與每步共用規則

| 規則 | 在 P4 怎麼落實 |
|---|---|
| closure 不可動（`tools/closure-guard.py`） | 〔✔〕本次實算 closure = **159**；`host/{calib,machsel,server,realrecord,record,hostframe,snapshot,client,realcmd,legs/*}.py`、`ident/{log,boardrun,skipwatch}.py`、`vision/camd.py`、`bench/jog.py`、`web/replay/main.js` 皆**不在**其中；`host/rate.py`、`source/provenance.py`、`plant/joints.py` 在其中，**只 import 不編輯**。每個 P4 commit 前跑 `uv run python tools/closure-guard.py`，輸出須為 `0 in it` |
| hwc schema 凍結；共用層先改 hw-console 再升 pin | 只有 P4.3a 動 hw-console（行為，不動 schema）；升 pin：`uv lock --upgrade-package hwc`（`pyproject.toml:100`；程序見 `docs/workflow.md:28`）；lock 只動 hwc 時 `test:changed` 只選 `SELECTED_BY = ("hwc-dependency",)` 的測試 |
| 真機路徑不 import mujoco／coal（`tests/test_real_no_sim_imports.py:10` 的 `MODULES`） | 新模組只 import stdlib＋numpy；`host/served/realrecord.py` 的重 import 移進 `make()`／`document()`（P4.3d） |
| 每檔 ≤ 300 行（`tests/test_repo_rules.py:18-51`，`OVER = {}`） | 每個新檔／被改檔列「行數預算」；`host/tapes/tape.py` 與 `host/tapes/tapeout.py` 分開以免逼近上限 |
| 規則 6：回放頁不跑 IK | q 與 base 由主機或匯出器提供；`kinds.js` 不做 IK |
| 規則 7：web 產物不手改 | 部署時用 `cp -c` 複製 `web/assets` 並以 `source.provenance.report()` 驗；過期就要 `--build-assets` |
| 重運算走 `sh tools/run.sh`（felix） | P4.3d 的 emu 驗證、P4.4 的 163 檔讀取、`test:changed` 皆經它；oscar 只跑幾秒內結束的檢查 |
| 每個 commit 立刻 push；`git commit --only -- <paths>`（共用 index） | 每步「commit 邊界」欄列出該 commit 的路徑集合 |
| 不碰序列埠 | 任何 P4 步驟都不 open 序列埠；felix 資料遷移只在 P1.10 後（舊 daemon 已停）做 |

---

## 6. 已驗證事實

### 6.1 沿用並本次重驗的事實

| # | 事實 | 證據 | 狀態 |
|---|---|---|---|
| F1a | felix 有 163 份 `run-*` 與 102 份 `link-*`（含 `.raw.N`）在 `~/tmp/sp2/runs` | felix `ls ~/tmp/sp2/runs \| grep -c "^run-"` → 163；`grep -c "^link-"` → 102 | 〔✔〕 |
| F1b | 這些 tape 是原型 `legsd.py` 寫的：header 帶 `"git"` 的有 **0** 份；最新一份的 header 沒有 `schema`，`to` 是 6 元素 list、`kind` 是行類型 | felix 對 `run-*.jsonl` 逐檔 `head -1 \| grep -c '"git"'` → 0；`head -1` 最新檔 | 〔✔〕 |
| F1c | 其他計數：136／163 有 `mode`；65 份 `to` 為 list、98 份為純量；29 份有 stat 行；`end` 無 `dropped`（0／163）；最新檔 `theta_cmd` 取到 2 位小數 | 設計稿的 felix `for f in run-*.jsonl …` 計數 | 〔◇〕動工前重跑 §P4.3b 的計數腳本 |
| F2 | `~/tmp/sp2/runs` 共 266 項；runs 2.0 G、board 231 M、data 3.1 G；felix 剩 50 GiB | `ls`、`du -sh`；`df -h ~` → 50Gi 可用 | 〔✔〕剩餘空間；〔◇〕大小 |
| F3 | `stewart2-twin.err.log` 最後一個 traceback 是「could not bind on any address out of [('100.118.39.104', 8730)]」：開機時 Tailscale 位址尚未存在，`ThrottleInterval 10` 每 10 s 重試一次寫出 traceback，所以 log 長到 52 MB；現行行程 pid 52436 健康 | felix `tail ~/Library/Logs/stewart2-twin.err.log`；`launchctl list` → `52436 1 com.stewart2.twin`（last-exit 1 即歷史啟動失敗） | 〔✔〕pid 與 last-exit；〔◇〕log 內容 |
| F4 | 真機行程已經 import MuJoCo／coal：`host/served/realrecord.py:35 from .record import …` → `host/record.py:38 from plant.plant import …` → `plant/plant.py:41 import mujoco`；另 `host/served/realrecord.py:33 from . import certify, hostframe, robotjson`，`host/served/reallive.py` 也 import `hostframe`；`tests/test_real_no_sim_imports.py:10` 的 `MODULES` 只有 `host.served.realrun, host.served.realmachine, host.host, host.legs.daemon`，不含這些 | 讀碼（三處 import 行逐行對過） | 〔✔〕靜態；實際 `sys.modules` 結果沿用設計稿的 import probe |
| F5 | closure = 159；P4 要改的檔都不在其中 | 本次 `closure()`（`tools/closure-guard.py:26`）實算 → 159；逐檔 `in c` 皆 False（`host/rate.py`、`source/provenance.py`、`plant/joints.py` 為 True） | 〔✔〕 |
| F6 | `calibration_sha()` 在 `host/legs/run.py:30` 與 `host/served/realrecord.py:138` 各定義一次 | 讀碼 | 〔✔〕 |
| F7 | hw-console `write_index` 用固定暫存名 `index.json.tmp`（`hwc/run.py:165`）；sim（8730）與 real（8731）共用 `runs/` 後兩個寫入者會互踩；`write`（`hwc/run.py:129-141`，寫入在 `:139 path.write_text(text)`）不是原子寫 | 讀碼（`/Users/chenliangyu/project/max-physical-lab/hw-console/hwc/run.py`） | 〔✔〕 |
| F8 | 回放頁在 `onLoad` 後 `history.replaceState(null,'',`?run=…`)` 洗掉其他參數 | `hwc/web/replay/page.js:133`（設計稿寫 :138，**行號有誤**，見 §7） | 〔✔〕 |
| F9 | `balance/sweep.py` 不是孤兒（`docs/simulation.md:58` 引用、有 `tests/test_balance_sweep.py`）；`bench/limits_plot.py` 零引用；`bench/oscillation.py:14 trajectory` 只被 `tests/test_bench_oscillation.py:10,15` 用；`web/control/pace.js` 的 importer 為 `tests/pace.test.mjs:4`、`tools/ghostlat.mjs:14` | `git grep -n limits_plot` 無輸出；`ls tests` 有 `test_balance_sweep.py`、`pace.test.mjs`；`bench/oscillation.py:10,14` 與 `tests/test_bench_oscillation.py:10,15` 已讀 | 〔✔〕limits_plot、trajectory；〔◇〕pace.js 的 importer 與 `balance/sweep.py` 的文件引用，P4.5 動工第一步用 `git grep` 重驗 |
| F10 | `bench.jog` 已綁 `127.0.0.1`（`bench/jog.py:284`）；只有 `lab:15 HTTP_PORT=${PORT:-8740}` 錯；`jog_http.py` 的 `do_GET`（`:53`）、`do_POST`（`:91`）沒有 Host／Origin 檢查；`stop_all`（`bench/jog.py:232-244`）在第一個 `OSError` 就停止煞車（`:236-241`）；`suite.py:89`、`tune.py:114`、`multi_tune.py:78`、`limits.py:143` 只在正常路徑呼叫 `rig.stop_all()`；`limits.py:72` 取 `bus_states()[0]` | 讀碼 | 〔✔〕 |
| F11 | `tools/felix-gc.sh` 已會清孤兒 `/tmp/sp2-run-*`，並**跳過活著的**（持有 `/tmp/sp2-lock-<id>` 或命令列含該路徑，`:27-33`）；felix 上目前有 `/private/tmp/sp2-run-1cda97fb…-28194` **與** `/private/tmp/sp2-run-3ba6e4174bd5…-45130` 兩個 | 讀 `tools/felix-gc.sh`；felix `ls -d /private/tmp/sp2-run-*` | 〔✔〕 |
| F12 | `npm run assets` 約 60 分（6 工作者），在 run slot 內 2–3 倍；部署必須重用 assets，除非 `source.provenance.report()`（`source/provenance.py:157`）回報過期 | `docs/workflow.md:9`；`source/provenance.py:157` | 〔✔〕`report()` 位置 |
| F13 | 備份到冷藏碟只能走 launchd → `uv`（uv 持有 FDA）；`com.kg.backup` 是範本；`/Volumes/TOSHIBA EXT/project-archive/stewart-platform-2-0/` 已存在，先例 `sp2-hang-hunt-20261125.tar.gz` | felix `launchctl list` 見 `com.kg.backup`；`ls "/Volumes/TOSHIBA EXT/project-archive/stewart-platform-2-0/"` | 〔✔〕 |
| F14 | `/etc/newsyslog.d` 需要 root，agent 不能裝；`newsyslog -r -f <conf>` 可免 root 執行 | 設計稿的 felix 查證 | 〔◇〕 |
| F15 | felix 的 `tailscale serve` 已把 443→127.0.0.1:8006、8443→127.0.0.1:8009 佔用；oscar 關了 accept-dns，`*.ts.net` 在 oscar 解析不了，所以 https `felix.tail8c391d.ts.net` 的 URL 會讓 oscar 打不開 playground | 設計稿的 `tailscale serve status`；全域 CLAUDE.md「accept-dns」段 | 〔◇〕serve 埠；規則段 〔✔〕 |
| F16 | 真機快照：`state=fault`、`drives=off ×6`；legs daemon（pid 18708）從 `z-wt` 跑；camd 以 nice 19 從 `board-wt` 跑；`camsrv` 從 felix main checkout 的 venv 跑 | 設計稿的 `ps`、`cat ~/tmp/sp2/ctl/status.txt` | 〔◇〕動工時（P1.10 前）重讀 |
| F17 | `jq` 在兩台都有（oscar `/opt/homebrew/bin/jq`、felix `/usr/bin/jq`）；全 repo 的 `.sh` 最大 296 行（`tools/cloud-lib.sh`），把 300 行規則擴到 `.sh` 不需要 `OVER` | `which jq`（兩台）；`git ls-files '*.sh' \| xargs wc -l` → 最大 296 | 〔✔〕 |

### 6.2 本次新查到的事實（設計稿沒有）

| # | 事實 | 證據 |
|---|---|---|
| N1 | `source.provenance.commit()` 回的是 `git describe --always --dirty --abbrev=12` 的**整串**：oscar 現在是 `archive/rl-round1/main-docs-742-g3ba6e4174bd5`，felix live 是 `archive/rl-round1/main-docs-434-g56a1832898bc`（因為 repo 有 19 個 tag）。它不是純 sha；dirty 時尾巴加 `-dirty` | `source/provenance.py:85-91`；oscar 與 felix 各跑 `git describe --always --dirty --abbrev=12`；`git tag \| wc -l` → 19 |
| N2 | `tools/where.sh` 會把自己與 `plat.sh` 經 ssh stdin 送到對面（`:68` `cat "$here/plat.sh" "$0" \| ssh … sh -s -- --probe`），對面只執行 `--probe`（`:60`），但**頂層 `:11` 的賦值也會在對面跑** | `tools/where.sh:11,60,68` |
| N3 | `tests/test_lane_place.py:14` 把 `run.sh`、`felix-lib.sh`… 複製到沙盒 `tools/`（`:28-29`），沙盒沒有 `deploy/endpoints.json`；`:15` 的 FELIX／OSCAR 是測試自己的 fixture | `tests/test_lane_place.py:14-15,28-29` |
| N4 | `tests/test_legs_pure.py:13` import `gap, record, runstat`，用 fixture `tests/fixtures/legs_realrun.jsonl.gz`（`:17`，2031 個 tick，`:57`），斷言 `recording_hash(rec) == command_hash(command(rec))`（`:65-72`）與 emu daemon 一次 run 的 `cmd_sha1`（`:82-83`）；設計稿的測試遷移清單漏了這個檔 | 讀 `tests/test_legs_pure.py` |
| N5 | `bench/lab_settings.py:4` 的 `READ_HZ = 500.0`，所以 `bench/motor.html:38`「位置讀取 400 Hz」是**錯的**，500 才對（設計稿 G-B1 因此可關閉） | `bench/lab_settings.py:4`、`bench/jog.py:57`、`bench/motor.html:38` |
| N6 | `machsel.server_cli` 對 sim 帶 `--log` 或 `--scale` 會 `ap.error`（`host/machsel.py:64-80` 內：「--log and --scale are for … real or emu」），所以 `sp2-host.sh` 只能在非 sim 時傳 `--log` | 讀 `host/machsel.py:64-80` |
| N7 | sim 的 session 快照在 `ROOT/design/out/live/snapshot.pkl`（`host/snapshot.py:48`）＝部署目錄內；每個 `~/deploy/sp2-<sha12>` 各有自己的一份，部署後第一次是冷啟動 | `host/snapshot.py:48`；`host/server.py:133` `keep=snapshot.PATH` |
| N8 | 既有測試用 monkeypatch 改路徑：`tests/test_real_scripts.py:98 monkeypatch.setattr(realrecord, "OUT", tmp_path)`、`tests/test_ident_boardcal.py:82 monkeypatch.setattr(camd, "OUT", …)`、`SP2_CALIBRATION` 環境變數（`tests/test_calib.py:79`、`test_ident_hostcalib.py:55`、`test_legs_emu.py:66`、`test_legs_signals.py:18`、`test_rezero.py:46`）；`host/cal/calib.py:141-142 default_path()` 已吃 `SP2_CALIBRATION` | grep 與讀碼 |
| N9 | 寫死 `design/out/runs` 的字串／預設：`host/client.py:195,264`（docstring／help）、`host/served/realcmd.py:90`（docstring）、`host/served/realrecord.py:52`（錯誤訊息）、`host/record.py:4,7,45`、`host/server.py:49`；`host/legs/daemon.py:178-179` 的預設是 `design/out/legs/{runs,ctl}`（不是 `~/tmp/sp2`） | `git grep -n "design/out/runs"` 與讀碼 |
| N10 | `docs/architecture.md:265`（營運步驟）**現行主張**用 `tailscale serve`；`docs/architecture.md:271` 提 plist `ExitTimeOut 60 s`；`docs/workflow.md:67` 含「使用者的即時機器是 oscar 本機的 `twin`」與「felix 是 twin 的家但現在停著」；`CLAUDE.md:66` 結尾也有「現在停著」 | 讀 `docs/architecture.md:261-271`、`docs/workflow.md:67`、`CLAUDE.md:66` |
| N11 | 「155 檔」出現在：`CLAUDE.md:41`、`docs/workflow.md:26`、`tools/closure-guard.py:2`、`tools/lint.sh:18`、`tests/test_closure_guard.py:125`（訊息）、`tests/test_units.py:3`（docstring） | `git grep -n "155"` |
| N12 | 「68.8」的真正曲柄引用：`CLAUDE.md:8`、`README.md:41`（68.80）、`docs/mechanism.md:31`（68.80）、`docs/process/README.md:137`（歷史，不動）；其餘 `68.8` 命中是別的數字（`docs/rl.md:102` 的 planner 數字、`docs/simulation.md`、`docs/mechanics.md` 等），**不能**用裸 `68.8` 當「過時字串」檢查 | `git grep -n "68\.8"` |
| N13 | `cad/hardware.json:2 "crank_len": 108.6`，`:4` 註明 CAD 是 68.8、STEP 重匯後刪除此鍵 | 讀 `cad/hardware.json` |
| N14 | `ident/skiplanding.py:97` 的 `--rig` 預設 `ASSETS / "rig.json"` 已經是**這份 checkout 自己的** build；改成 `paths.rig_json()` 不改行為，只在該模組不再需要 `ASSETS` 時才能省掉 `plant.plant` import | `ident/skiplanding.py:97,101` |
| N15 | felix `~/deploy` 內只有 `sp2-live`（`56a18328`）；oscar 沒有 `~/deploy`；`deploy/`、`host/paths.py`、`host/crankrig/`、`host/shadow/`、`tests/test_paths.py`、`tests/test_entrypoints.py` 目前都**不存在** | `ls`（兩台） |
| N16 | `web/replay/main.js` 100 行；`kind === 'script'` 分支在 `:52`（onLoad）與 `:77`（onFrame）；sim-ball 本體 `:61-72`、`:83-93`；`m.hits` 直接讀（`:68`）所以非 sim-ball 的 meta 會丟例外 | 讀 `web/replay/main.js` |
| N17 | `host/served/realrecord.py` 現況：156 行；`Recording.__init__`（`:48-56`）只擋 `OUT/<name>.json` 存在；`unique()`（`:114-120`）卻會悄悄改名 `-2`、`-3`；`make()`（`:123-135`）；`meta["rate"]`（`:68`）與 `host/served/realcmd.py:94 meta["hz"]` 重複同一個值 | 讀碼 |
| N18 | `host/tapes/runlog.py` 現況：`Run.save` 寫 npz（`:75-86`）、`Run.load`（`:88-97`）要求 `d["frame_truth_t"]` 必存在（`:97`）；`Health` 是欄位式陣列（`:29-50`，`FIELDS`＋`BUS_FIELDS` 是 core、`LEG_FIELDS` 是每腿 6 個），所以 `from_tape` 直接建 `Health(True, t, core, leg)`，不需要 `Health.of` | 讀 `host/tapes/runlog.py:27-97` |

---

## 7. 與設計稿的差異（以程式碼為準，逐項說明）

| # | 設計稿說 | 程式碼實際 | 本章的處理 |
|---|---|---|---|
| D1 | 部署後 `/api/deploy.git` 等於 `git rev-parse --short origin/main`；範例 `"git": "3ba6e417-dirty?"` | `commit()` 回 `git describe` 整串（N1），`--short` 是 7 碼，兩者**永遠不相等** | `/api/deploy` 同時給 `git`（原字串，與 tape header 一致）、`sha`（解析出的 12 碼）、`dirty`（bool）；解析規則 `r"(?:g)?([0-9a-f]{12})(-dirty)?$"` 寫在 `host/deployinfo.py`（**不改** `source/provenance.py`，它在 closure）；驗收與部署輪詢一律比 `sha`，對照值用 `git rev-parse --short=12` |
| D2 | `tools/where.sh:11` 改成頂層 `jq` 讀 `endpoints.json`（「ssh-on-stdin 部分不變」） | 對面也會執行頂層賦值（N2），對面沒有 repo 與 `deploy/endpoints.json` | 讀 `endpoints.json` 的賦值移到 `--probe` 提前結束（`:60`）**之後**，只在本機流程執行；對面只收到已解析的主機字串（不需要） |
| D3 | `tools/felix-lib.sh:5-6` 改成 `jq` 讀 | `tests/test_lane_place.py` 把它複製進沙盒（N3） | `felix-lib.sh` 以 `${here:-$(dirname "$0")}/../deploy/endpoints.json` 解析，找不到檔或沒有 `jq` 就 `exit 2` 並說明（**不退回寫死值**，否則會重建第二個真相）；`tests/test_lane_place.py` 的 `Box` 多複製 `deploy/endpoints.json` 到 `tmp/deploy/` |
| D4 | 測試遷移只提 `tests/test_legs_record.py`、`test_legs_protocol.py` | `tests/test_legs_pure.py` 也依賴 `record`、`runstat`、`gap`，並釘了 `recording_hash` 關係（N4） | 納入 P4.3b／P4.3c 的測試清單；`command()` 保留最後一個樣本會改變 `command_hash` 的值，`test_legs_pure.py:65-72` 的斷言是**關係式**（`h == command_hash(c)`），不受影響，但 `:72` 的 `len(half) > 1000` 要核對；fixture 重播長度多一個 DT |
| D5 | `docs/architecture.md` 263-265 寫「即時機器是 oscar 本機的 twin」要改成 felix 服務 | 該句在 `docs/workflow.md:67`，不在 architecture.md；architecture.md:265 **現行推薦 `tailscale serve`** | P4.6：`architecture.md:265` 整段**改寫**成「不採 `tailscale serve`、綁 Tailscale IP＋等位址」並寫原因（F15、F3）；`workflow.md:67` 改寫 |
| D6 | hw-console `page.js:138`、`page.js:87`；`run.py:137-139` | 實際 `page.js:133`（replaceState）、`:88`（invalid 禁用）；`run.py:129-141`（`write`，寫入在 `:139`）、`:143-156`（`_index_entry`）、`:158-171`（`write_index`，tmp 在 `:165`） | P4.3a 使用實際行號；動工時以 `grep -n` 重定位 |
| D7 | 「過時字串 grep」：`停著`、`68.8`、`155 檔` 應 0 命中 | 裸 `停著` 會命中 `docs/compute.md` 的「停著的 lane 箱」；裸 `68.8` 會命中無關數字（N12） | 改用精準樣式：`現在停著`、`曲柄[^|]{0,24}68\.8`（再排除 `docs/process/`）、`155 ?檔`、`~155` |
| D8 | G-B1：motor.html 400／500 Hz 待查 | 已查：`READ_HZ = 500.0`（N5） | 關閉 G-B1；P4.7 直接改，並加測試對照 `bench.lab_settings.READ_HZ` |
| D9 | `ident/skiplanding.py` `--rig` 改 `paths.rig_json()`，「z-wt 依賴消失」 | 預設本來就是本 checkout 的 `ASSETS/rig.json`（N14） | 降為**可選**：只在模組內其餘處不再用 `ASSETS` 時才換；否則不動（沒有行為收益） |
| D10 | `host/tapes/tape.py` ≤ 280 行含 `write_run`、頻道常數 | 來源 `host/legs/record.py` 現檔 163 行（`host/tapes/tape.py` 尚不存在），加上 `header`、`provenance`、`calibration_identity`、tape/0 正規化、事件解析、`write_run`、兩份頻道表會逼近 300 | 拆成 `host/tapes/tape.py`（容器、reader、header、provenance、identity；≤ 250）與 `host/tapes/tapeout.py`（`write_run`、`LEGS_CHANNELS`、`SCRIPT_CHANNELS`；≤ 160） |
| D11 | `Recording` 檢查「tape 或 doc 任一存在就拒」，`realrecord.OUT` 改 `paths.runs_dir()` | 既有測試 monkeypatch `realrecord.OUT`（N8） | 保留模組屬性 `OUT`（import 時取 `paths.runs_dir()`），另加 `tapes_dir()` 於呼叫時取；測試改用 `monkeypatch.setenv("SP2_STATE_DIR", …)` 同時重導兩者；`test_real_scripts.py:98` 改寫成 `setenv` |
| D12 | `Run.from_tape` 與「記憶體中的 Run」逐陣列相等 | `frame_px` 是不等長 list，`Run.save`／`load` 本來就以 NaN 補齊再去掉 NaN 列（`host/tapes/runlog.py:79-97`） | 驗收改為：`Run.from_tape(write_run(run))` 與 `Run.load(run.save(...))`（既有的正規化）逐陣列 `np.array_equal(equal_nan=True)`，`frame_px` 逐幀相等；不宣稱對「含部分 NaN 列的 px」位元相等 |
| D13 | `deploygate.verdict(info, svc, force_human)` | 規則「無回應但有行程持有 label」需要 launchd 的 pid，簽名沒有這個輸入 | 簽名改為 `verdict(info, svc, force_human, label_pid)`；`label_pid` 由 CLI 以 `launchctl print gui/$(id -u)/com.stewart2.<svc>` 取得（純函式不碰 launchctl） |
| D14 | `sp2-host.sh` 範例同時傳 `--log` | sim 帶 `--log` 會被 `server_cli` 拒（N6） | `--log` 只在 `SP2_MACHINE` 不是 `sim` 時傳；`--scale` 不由 sp2-host 傳（emu 才有意義，預設 1） |
| D15 | 部署完成後「sim 與 snapshot」未提 | 快照在部署目錄內（N7） | `docs/deploy.md` 寫明：部署後 sim 第一次冷啟動，快照不遷移（不賭 pickle 跨版本） |
| D16 | `tests/test_closure_guard.py:125` 改成 `--count` 比對 | 該行是 `> 100` 的粗斷言＋「~155」訊息 | 改成 `--count` 輸出 == `len(closure(ROOT, ROOTS))`，並把訊息、`tools/closure-guard.py:2`、`tools/lint.sh:18`、`tests/test_units.py:3`、`docs/workflow.md:26`、`CLAUDE.md:41` 的「155」一併改成指向 `--count` |
| D17 | `host/legs/daemon.py:176-179` 預設改 `paths.*` | 預設是 `design/out/legs/{runs,ctl}`，felix 實際靠環境變數指到 `~/tmp/sp2`（舊 `lg`） | 仍改為 `paths.tapes_dir()`／`state_dir()/ctl`（P1.8 會刪此檔，這只是讓過渡期 grep 測試綠）；felix 的舊 `lg` 不受影響，因為它自己帶環境變數 |
| D18 | `felix-gc.sh` 不需改碼，P4.5 只執行 | 同意，但 felix 上現有**兩個** `/private/tmp/sp2-run-*`，第二個（`3ba6e417…`）可能是活的 | P4.5 先 `-n`，只對輸出 `would: remove` 的執行；看到 `busy:` 的不理（腳本自己會跳過） |

---

## 8. 格式與流程規格（被步驟引用）

### 8.1 `~/sp2-state` 目錄（felix；`SP2_STATE_DIR`）

```
calibration.json  calibration.history/     P0 calstore（P0.7 由 calibration.current.json 複製而來）
env/{sim,real,camd}.env                     SP2_MACHINE、SP2_RIG、SP2_SHADOW（real：SP2_MACHINE=real:sn:<USB serial>，13 §A7；SP2_RIG=platform|crank-level）；唯一的環境檔規格（00-R21）
tapes/  tapes/legacy/                       sp2.tape/1；tape/0 的複本（P4.4）
links/  links/legacy/                       link-*.jsonl(.raw.N)
runs/                                       hwc.run/1 衍生檔＋index.json（8730 與 8731 都服務 /runs/）
board/                                      camd 錄製
ctl/status.txt                              暫時：camd 讀的 G474 狀態檔（P1.8 刪 camd `legs_status` 後不再需要，00-R19）
run/{serial.owner,camera.owner,camd.sock,deploy.lock}  揮發；備份排除（camera.owner：13 §A9；camd.sock：06 P3.2b）
logs/<svc>.{out,err}.log(.1-.3)
legacy/                                     zero-unbounded.json、tidy-manifest.json、舊 plist
deploy.log                                  JSONL
MANIFEST.sha256  migrate-<utc>.json
```
oscar／dev／測試的預設 `SP2_STATE_DIR` 不設 → `ROOT/design/out`，所有 `*_dir()` 回今天的路徑（`runs` = `design/out/runs`、校準 = `design/out/calibration.json`、`host/cal/calib.py:40`）。

### 8.2 `deploy/endpoints.json`（`sp2.endpoints/1`）

```json
{"schema": "sp2.endpoints/1",
 "hosts": {"felix": {"ip": "100.118.39.104", "ssh": "chenliangyu@100.118.39.104"},
           "oscar": {"ip": "100.79.106.79",  "ssh": "chenliangyu@100.79.106.79"}},
 "services": {
   "dev":       {"host": "local", "port": 8710, "bind": "loopback"},
   "scratch1":  {"host": "felix", "port": 8711, "bind": "tailnet"},   // 09 §A：emu 驗收用的臨時 hub（07 P4.3d）
   "scratch2":  {"host": "felix", "port": 8739, "bind": "tailnet"},   // 同上（04 E3）
   "clouddash": {"host": "local", "port": 8720, "bind": "loopback"},
   "sim":       {"host": "felix", "port": 8730, "bind": "tailnet", "label": "com.stewart2.sim",  "page": "/control.html"},
   "real":      {"host": "felix", "port": 8731, "bind": "tailnet", "label": "com.stewart2.real", "page": "/control.html"},
   "legsd":     {"host": "felix", "port": 8740, "bind": "tailnet", "retire": "P1.8"},
   "bench":     {"host": "local", "port": 8745, "bind": "loopback"},
   "camsrv":    {"host": "felix", "port": 8750, "bind": "tailnet", "retire": "P3.10"},
   "camd":      {"host": "felix", "port": 8751, "bind": "loopback", "label": "com.stewart2.camd"}},   // 10-C13：只在 loopback，頁面經 hub 的 /api/camera/*
 "allow": ["100.79.106.79"]}
```
埠與現況對照：8710＝`host/server.py` 預設（`host/machsel.py:68`）；8730＝felix playground；8740＝legs daemon（`docs/entrypoints.md:25`）；8745＝`bench.jog` 新預設（`docs/entrypoints.md:27`）；8750／8751＝`camsrv`／`vision.camd`（`vision/camd.py:42` 為 8751）。**`bench` 的 8745 也要寫進 `bench/jog.py` 的埠常數來源**：目前 `lab:15` 是 8740（錯），`bench/jog.py` 的實際預設埠在 P4.1c 以 `grep -n "8745\|8740" bench/jog.py lab` 核對後與 endpoints 對齊。

### 8.3 `sp2.tape/1`

- **行類型**：`header`（第一行）、`tick`*、`event`*、`end`（恰一行；其後只可能接 `stat`）、`stat`?（事後 append，沿用現行 `append_stat`，`host/legs/record.py:102-104`）。每行的 `"kind"` 欄是行類型（`host/legs/record.py:81,124`），所以 run 種類放在 header 的 **`run_kind`**（不是 `kind`）。
- **header 欄位**：`schema`（`"sp2.tape/1"`）、`run_kind`（`legs-run|script|balance|catch|return|rally|ident`）、`channels`（`{"tick": [ch…], "event:<type>": [ch…]}`，`ch = {name, shape, unit, frame}`）、扁平 provenance 鍵（見 P4.3b `provenance()`：`git, calibration_sha, calibration_rev, calibration_legacy, machine, rig, scale, hz, fw, cfg, host_role, robot_hash, rig_sha, crank_mm`）、該 run 自己的鍵（legs：`wall,t,to,gate,dur,th0,mode,shape,ease_s,zero_deg,turns,cmd_sha1?,replay_of?,link_log`；script：`name,label,script,params`）。舊鍵名**原封不動**（`git`、`calibration_sha`、`machine`、`scale`、`hz`），舊 reader 照用。
- **tick／event**：只有 header `channels` 宣告的頻道；NaN 以 `null` 表示。
- **end**：`phase, why, dropped, write_error?, loop, trim?, prog?`。`dropped` 缺 → 讀成 `None`（**未知**，不是 0）。
- **壓縮與原子性**：批次 tape 為 `.jsonl.gz`，寫 `.part` 後 `os.replace`，最終名以 `O_EXCL` 取得；legs run 為串流 `.jsonl`（每行 flush，沿用 `RunWriter`）。
- **Reader 忽略未知鍵**（沿用 `tests/test_legs_record.py:52 test_unknown_header_and_end_keys_are_ignored`）。
- **wire 位元組**（P2.2 若錄）：`event` 類型 `wire` `{t, dir: "tx|rx", hex}`；沒錄就由獨立 link log 保存。
- **tape/0（舊檔）正規化**（只在 `read()` 內，**絕不改寫磁碟**）：無 `schema` → `rec.schema = "sp2.tape/0"`；純量 `to` → `[to]*6`；無 `mode` → 以 `host/legs/run.py:25-28 SHAPE` 的 `shape` 文字反查，查不到 `mode = None`；`end.dropped` 缺 → `None`；`git`、`machine`、`cmd_sha1` 缺就保持缺，readers 一律 `.get`。

### 8.4 `GET /api/deploy`（`sp2.deploy/1`）

```json
{"schema": "sp2.deploy/1", "service": "sim|real|dev", "pid": 52462, "started": 1795800000.1, "uptime_s": 7340,
 "git": "archive/rl-round1/main-docs-742-g3ba6e4174bd5", "sha": "3ba6e4174bd5", "dirty": false,
 "cwd": "/Users/chenliangyu/deploy/sp2-3ba6e4174bd5",
 "machine": {"kind": "sim|emu|real", "device": "/dev/cu.usbmodem11301|null", "rig": "platform|crank-level"},
 "calibration": {"path": "…", "sha256": "…", "rev": 7, "legacy": true, "signed_off": true},
 "assets": {"robot_hash": "…", "stale": []},
 "state_dir": "/Users/chenliangyu/sp2-state",
 "power": {"state": "off|on|stopped|fault|enabling|releasing", "drives": ["off","off","off","off","off","off"]}}
```
`power` 只有 emu／real 有（來自 P1.1 `Session.view()`，在 runner 鎖內讀一次）。`service` 取環境變數 `SP2_SERVICE`（`sp2-host.sh` 設；缺省 `dev`）。路由掛在 `hwc.serve.access` middleware 之內（與 `host/server.py` 其他路由同一道守衛，`tests/test_host_server.py:60-71` 的 403 行為涵蓋）。

### 8.5 `deploy.log` 行（JSONL，只 append）

`{"utc","svc","sha","prev","phase":"staged|building|checked|live|refused|rolled_back","gate":{"code","msg"},"who":"agent|human","force_reason":null,"assets":"cloned|built","check":{…},"elapsed_s"}`

### 8.6 `deploy-felix.sh <svc> <sha|main>` 流程（在 felix 上跑）

0. `lockf -k ~/sp2-state/run/deploy.lock …`（同時只有一個部署；macOS 沒有 `flock`〔oscar `which flock` 查無〕，改用 `lockf`，與 `tools/felix-gc.sh:27` 同款）。
1. `git -C ~/project/max-physical-lab/stewart-platform-2-0 fetch origin`，解析 sha（12 碼）。
2. **閘 1**（real／camd）：`uv run python -m host.deploygate <svc>`；拒絕就寫 `deploy.log`（`phase: refused`）並 exit 2。
3. `git worktree add --detach ~/deploy/sp2-<sha12> <sha>`（已存在就重用）；`uv sync --frozen`；之後 `git -C <staging> status --porcelain` 必須為空（`.venv`、`web/assets`、`design/out` 都是 gitignored：`.gitignore:3,5,6,9`），否則 `provenance.commit()` 會帶 `-dirty`，exit 7。
4. assets：有 `--assets-from <lane dir>` 時呼叫 `deploy/harvest-assets.sh`（13 §A11，收割 stamp-day lane 的產物，必須在 `felix-gc` 之前）；否則 `cp -cR ~/deploy/<svc>/web/assets` 到 staging（APFS clone）；`uv run python -c "from source import provenance; print(provenance.report())"`；有過期 → exit 4「stale: rerun with --build-assets」。`--build-assets`：在 staging 以 `nohup sh tools/lane.sh 6 npm run assets > … 2>&1 < /dev/null &` 背景跑（記憶規則 ssh-detach；寫 `phase: building`），腳本結束，等 job 完成後人／agent 再叫一次。
5. `uv run python -m host.server --check --machine "$SP2_MACHINE" [--rig …]`（staging 內）；`ok` 為 false → exit 5。
6. **閘 2**（real）：再跑一次閘；P1.1 起加 `POST /api/deploy/hold`（僅 loopback）使 enable 在 120 s 內被拒（`deploy_pending`），避免窗口內有人上電。
7. `ln -sfn sp2-<sha12> ~/deploy/<svc>`；`launchctl kickstart -k gui/$(id -u)/com.stewart2.<svc>`。
8. 輪詢 `GET /api/deploy` 直到 `sha` 等於目標（≤ 90 s）；逾時自動回滾到 `prev`（重指 symlink＋kickstart）並 exit 6。
9. 寫 `phase: live`。保留最近 3 個且沒有 symlink 指向的 `~/deploy/sp2-*` 由 `backup.sh` 清（見 P4.2b）。

---

## 9. 步驟

每步：**檔案**（增／改／刪）、**函式／類別**、**行為**、**測試**（按名稱）、**驗收**（可量測）、**commit 邊界**、**回滾**。合併閘每步都是 `npm run lint` + `npm run test:changed` + `closure-guard`＝0；felix 端無 commit 的步驟標 **[felix]**。

### P4.1a — `host/paths.py` 與 `deploy/endpoints.json`（P0.1 之前）

**檔案（增）**：`deploy/endpoints.json`（§8.2）、`host/paths.py`（≤150 行，只 import stdlib）、`tests/test_paths.py`。

**`host/paths.py` 介面**：
```python
ROOT: Path
def state_dir() -> Path          # $SP2_STATE_DIR 或 ROOT/"design"/"out"
def calibration_path() -> Path   # $SP2_CALIBRATION 或 state_dir()/"calibration.json"   （oscar 預設 == host.cal.calib.PATH）
def tapes_dir() -> Path          # state_dir()/"tapes"
def links_dir() -> Path          # state_dir()/"links"
def runs_dir() -> Path           # state_dir()/"runs"            （oscar 預設 == host/record.py:45 OUT）
def board_dir() -> Path          # state_dir()/"board"
def logs_dir() -> Path; def run_dir() -> Path
def rig_json() -> Path           # ROOT/"web"/"assets"/"rig.json"（沒有環境變數覆寫）
def endpoints() -> dict          # 讀 deploy/endpoints.json；$SP2_ENDPOINTS 只給測試；lru_cache
def url(service) -> str; def port(service) -> int; def bind_addr(service) -> str   # tailnet→host ip；loopback→127.0.0.1
def ssh(host) -> str
def main(argv) -> int            # python -m host.paths url sim | port camd | state | ssh felix | table（印服務表）
```
- **行為**：import 時不建任何目錄；`*_dir()` 只回路徑，寫入端自己 `mkdir(parents=True, exist_ok=True)`。`calibration_path()` 的優先序必須與 `host/cal/calib.py:141-142` 現行 `default_path()` 一致（N8、N16）。
- **測試**（新 `tests/test_paths.py`）：`test_defaults_are_todays_paths`（無 env：`runs_dir() == ROOT/"design/out/runs"`、`calibration_path() == host.cal.calib.PATH`）；`test_state_dir_env_moves_everything`；`test_calibration_env_beats_state_dir`；`test_endpoints_schema`（每個 service 有 host 與 port、`host` 是 `hosts` 的鍵或 `"local"`、埠不重複）；`test_paths_imports_stdlib_only`（subprocess：`numpy` 不在 `sys.modules`）。
- **驗收**：上述 5 個測試綠；`closure-guard` 0；`uv run python -m host.paths url sim` 印出 `http://100.118.39.104:8730`。
- **commit 邊界**：`deploy/endpoints.json host/paths.py tests/test_paths.py`。**回滾**：`git revert`（沒有呼叫端）。

### P4.1b — Python 呼叫端改用 `host/paths`

| 檔:行（現況） | 改法 |
|---|---|
| `host/cal/calib.py:141-142 default_path()` | 回傳 `paths.calibration_path()`；`PATH`（`:40`）保留給測試。P0 若已落地，`calstore` 已用 paths |
| `host/server.py:49 RUNS`、`:116-117` | `RUNS` 刪除；`make_app()` 內 `runs = paths.runs_dir(); runs.mkdir(...); add_static("/runs/", runs)`（呼叫時取，不在 import 時） |
| `host/record.py:45 OUT` | `OUT = paths.runs_dir()`（import 時取；`-o` 預設用它）；`:4,7` docstring 同步 |
| `host/served/realrecord.py:35`（OUT 經 record）、`:52` 訊息 | 沿用 `OUT`（D11）；訊息改用實際路徑，不寫死 `design/out/runs`；重 import 診斷在 P4.3d |
| `host/client.py:195,264`、`host/served/realcmd.py:90` | docstring／help 改成「`<runs_dir>/NAME.json`（`host.paths`）」 |
| `vision/camd.py:42-43` | `BIND = paths.bind_addr("camd")`、`PORT = paths.port("camd")`、`OUT = paths.board_dir()`（保留模組屬性，`tests/test_ident_boardcal.py:82` 仍可 monkeypatch）；`LEGSD` → `paths.state_dir()/"ctl"/"status.txt"`，標 TEMPORARY（P1.8 刪）；docstring `:3,11-15` 的 curl 範例改成 `$(uv run python -m host.paths url camd)` |
| `host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51-52` | `paths.url("legsd")`、`paths.url("camd")`、`paths.ssh("felix")`；`LG`（`skipwatch.py:52`）保留到 P3.7 |
| `ident/skiplanding.py:97` | **可選**（D9）：僅在模組不再需要 `ASSETS` 時換成 `paths.rig_json()` |
| `host/legs/daemon.py:164-168,176-179` | `--port` 預設 `paths.port("legsd")`、`--runs` 預設 `paths.tapes_dir()`、`--ctl` 預設 `state_dir()/ctl`；`open_session` 的 link log 路徑 `paths.links_dir()/f"link-{stamp}.jsonl"`（P1.8 會刪此檔） |

- **測試**：既有 `tests/test_ident_boardrun*`、`test_ident_skipwatch.py`、`test_vision_*`、`test_real_scripts.py`、`test_calib.py`、`test_host_server.py` 全綠（不改斷言）；新增在 `tests/test_paths.py`：`test_server_runs_dir_follows_state_dir`（`SP2_STATE_DIR` 設在 tmp → `make_app()` 的 `/runs/` 指向 `tmp/runs`）。
- **驗收**：預設環境下所有路徑與改前**逐字相同**（`test_defaults_are_todays_paths`）。
- **commit 邊界**：上表所有檔＋`tests/test_paths.py`。**回滾**：`git revert`。

### P4.1c — shell／node／文件呼叫端與單一來源測試

- `tools/felix-lib.sh:5-6`：`felix`／`oscar` 由 `jq -r .hosts.felix.ssh "${here:-$(dirname "$0")}/../deploy/endpoints.json"` 取得；沒有 `jq` 或檔案 → 印原因、`exit 2`，**不退回寫死值**（D3）。`tests/test_lane_place.py` 的 `Box` 多複製 `deploy/endpoints.json` → `tmp/deploy/`（`:28-29` 迴圈旁）。
- `tools/where.sh:11`：賦值移到 `--probe` 結束（`:60`）之後、`for r in oscar felix`（`:63`）之前（D2）；`eval "host=\$$r"`（`:67`）不變。
- `lab:15`：`HTTP_PORT=${PORT:-$(jq -r .services.bench.port deploy/endpoints.json)}`（目前 8740，錯；應為 8745）；`lab` 已 `cd` 到 repo 根（`:13`），相對路徑可用。
- `tools/pgperf.mjs:5`：預設 URL 由 `JSON.parse(readFileSync('deploy/endpoints.json'))` 組出；用法字串寫 `<felix>`。
- `host/server.py:5` docstring：`SP2_ALLOW=<oscar ip>`（指向 `deploy/endpoints.json`）。
- `README.md:24`：URL 寫 `http://<felix>:8730/control.html`，並註明「位址：`deploy/endpoints.json`」。
- **測試**：`tests/test_paths.py::test_no_felix_literal_in_code`：`git grep -nE '100\.118\.39\.104|100\.79\.106\.79' -- '*.py' '*.sh' '*.mjs' '*.js' lab` 除 `deploy/endpoints.json` 與 `tests/` 外必須為空。現況命中（〔✔〕）：`host/server.py:5`、`host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51`、`tools/felix-lib.sh:5,6`、`tools/pgperf.mjs:5`、`tools/where.sh:11`、`vision/camd.py:3,11,12,13,14,15,42`，共 7 檔 14 行。`tests/` 內的 fixture IP（`tests/test_host_access.py:18-19`、`tests/test_lane_place.py:15`）保留，因為測試要釘它檢查的值。
- **驗收**：grep 0 命中；`sh tools/where.sh` 仍印兩台（手動跑一次，輕量）；`tests/test_lane_place.py` 全綠；`PORT= sh lab`（只看 `HTTP_PORT` 變數，不啟動）解出 8745。
- **commit 邊界**：`tools/felix-lib.sh tools/where.sh lab tools/pgperf.mjs host/server.py README.md tests/test_lane_place.py tests/test_paths.py`。**回滾**：`git revert`。

### P4.2a — `host.server --check` 與 `GET /api/deploy`

**檔案（增）**：`host/preflight.py`（≤200 行）、`host/deployinfo.py`（≤150 行）、`tests/test_server_check.py`、`tests/test_deploy_info.py`。**（改）**：`host/machsel.py`、`host/server.py`、`tests/test_real_no_sim_imports.py`。

- `host/preflight.py`：`check(spec, rig) -> {"ok": bool, "problems": [str], "facts": {...}}`，重 import 只在 `check()` 內。依序：(1) import `host.served.reallive`（real／emu）或 `host.live`（sim）；(2) `json.loads(paths.rig_json().read_text())`；(3) `source.provenance.report()` 必須回空（否則 problem 點名產品與重跑指令）；(4) real：`machsel.gate(spec)`（`host/machsel.py:87-97` 的 `require_signed`；P0 後改 `calstore.read()`＋簽核紀錄）；(5) `paths.state_dir()` 可寫（建立並刪除探針檔）；(6) `deploy/endpoints.json` 可解析。**絕不開序列埠、不建 `Live`**。
- `host/machsel.py`：`server_cli`（`:64-80`）加 `--check`（store_true）、`--rig`（P1.7 才有意義；之前只收 `platform`）；`add_argument`（`:54-56`）的 `--machine` 預設改 `os.environ.get("SP2_MACHINE", "sim")`；新增 `describe(spec, rig) -> dict`（`{"kind","device","rig"}`，P1.5 的 `hello.machineInfo` 與 `/api/deploy.machine` 共用）。
- `host/deployinfo.py`：`facts(spec, rig) -> dict`（啟動時算一次，含 N1 解析出的 `sha`／`dirty`，D1）；`add_routes(app, facts, live_getter)` 掛 `GET /api/deploy`（§8.4）。
- `host/server.py`：`main()`（`:124-136`）在 `qos.interactive()`（`:128`）之前處理 `--check`：`print(json.dumps(preflight.check(...)))`；`sys.exit(0 if ok else 1)`；`make_app()`（`:100-121`）在 `inspect.add_routes` 之後 `deployinfo.add_routes(...)`。`host/server.py` 目前 138 行，預算 ≤ 150。
- **測試**：`tests/test_server_check.py`：`test_check_sim_ok_without_serial`（monkeypatch `SerialTransport` 一建構就丟）、`test_check_real_refuses_unsigned`（tmp 的 placeholder 校準 → `ok False`，problem 點名 bring-up 步驟）、`test_check_reports_stale_assets`（假的 provenance 項）。`tests/test_deploy_info.py`：`test_api_deploy_sim_has_no_power`、`test_api_deploy_emu_reports_power_off`（沿用 `tests/realws.py` 與 emu fixture；起 emulator 的標 `slow`）、`test_api_deploy_is_access_guarded`（非允許來源 403，比照 `tests/test_host_server.py:60-71`）、`test_sha_parsed_from_describe`（餵 `archive/rl-round1/main-docs-742-g3ba6e4174bd5` 與 `…-dirty` 與純 12 碼，三種都得到 12 碼 `sha`；dirty 對）。`tests/test_real_no_sim_imports.py:10` 的 `MODULES` 加 `host.deployinfo`。
- **驗收**：oscar sim `uv run python -m host.server --check` exit 0、< 15 s；`--machine real:/dev/null --check` exit 1，輸出含 “unsigned／invalid” 且沒有序列埠開啟紀錄；`closure-guard` 0。
- **commit 邊界**：`host/preflight.py host/deployinfo.py host/machsel.py host/server.py tests/test_server_check.py tests/test_deploy_info.py tests/test_real_no_sim_imports.py`。**回滾**：`git revert`。

### P4.2b — `deploy/` 工具（repo）

| 檔案（增） | 行數預算 | 內容 |
|---|---|---|
| `deploy/sp2-host.sh <service>` | ≤120 | **plist 唯一目標**。(1) source `~/sp2-state/env/<service>.env`；(2) export `SP2_STATE_DIR=~/sp2-state`、`SP2_SERVICE`、`SP2_ALLOW=$(jq -r '.allow\|join(",")' deploy/endpoints.json)`；(3) **等綁定 IP 出現**（`ifconfig \| grep -q "inet $ip "`，每 2 s，最長 180 s；修 F3），逾時 `exit 75`，launchd 在 `ThrottleInterval` 後重試，不再每 10 s 噴 traceback；(4) 日誌 > 50 MB 就輪替（`<svc>.{out,err}.log` → `.1`–`.3`）；(5) `exec uv run --frozen python -m <module> <port> <ip> --machine "$SP2_MACHINE" [--rig "$SP2_RIG"] [--log ~/sp2-state/links/link-$(date +%Y%m%d-%H%M%S).jsonl]`：`--rig` 只在 `SP2_RIG` 有設時傳；**`--log` 只在 `SP2_MACHINE` 非 `sim` 時傳**（N6／D14）。模組：sim、real 為 `host.server`；camd 為 `vision.camd`（P3.2）。`exec` 讓 launchd 的 SIGTERM 直達 Python（`host/server.py:82-85` 的 SIGHUP 與 aiohttp 的 SIGTERM 都會走 session 關閉並送 stop） |
| `deploy/launchd/com.stewart2.{sim,real,camd,backup}.plist.in` | — | 範本，`@HOME@`、`@SVC@` 代換。sim／real／camd：`ProgramArguments=[/bin/sh, @HOME@/deploy/@SVC@/deploy/sp2-host.sh, @SVC@]`、`WorkingDirectory=@HOME@/deploy/@SVC@`、`KeepAlive={SuccessfulExit=false}`（00-R17、13 §A6：fatal 時 hub `exit(75)` 交 launchd 重啟；正常停止 exit 0 不重啟）、`RunAtLoad=true`、`ThrottleInterval`＝real 30、sim 與 camd 10、**`ExitTimeOut=60`**（讓 `docs/architecture.md:271` 的敘述成真）、`ProcessType=Interactive`、`StandardOutPath`／`StandardErrorPath=@HOME@/sp2-state/logs/@SVC@.{out,err}.log`、`EnvironmentVariables.PATH` 同現行 plist。backup：`ProgramArguments=[@HOME@/.local/bin/uv, run, --no-project, /bin/bash, @HOME@/deploy/sim/deploy/backup.sh]`（uv-FDA 模式，F13，同 `com.kg.backup`）、`StartCalendarInterval {Hour 4, Minute 20}`、`RunAtLoad=false`。camd：app bundle `open -W -a` 變體留註解，由 P3.10／U6 決定 |
| `deploy/install.sh <svc> [--uninstall]` | ≤120 | 範本渲染到 `~/Library/LaunchAgents/com.stewart2.<svc>.plist`（先 diff；相同就只印不動）、`plutil -lint`、`launchctl bootout gui/$(id -u)/<label> 2>/dev/null`、`launchctl bootstrap gui/$(id -u) <plist>`。`real` 必須先過 `uv run python -m host.deploygate real`（與 §8.6 閘 1 同一個閘）。冪等 |
| `deploy/deploy-felix.sh <svc> <sha\|main> [--build-assets] [--force-human]` | ≤250 | §8.6 |
| `deploy/backup.sh` | ≤150 | 把 `~/sp2-state` 鏡像到 `/Volumes/TOSHIBA EXT/sp2-state/`：`rsync -rt --exclude 'run/' --exclude '*.part'`（僅本機到本機；openrsync 的本機複製可用，push 不可，見專案 CLAUDE.md「openrsync」條）；對上次後有變的檔維護 `MANIFEST.sha256`；> 100 MB 的 log 以「複製後截斷」輪替；保留最近 3 個且無 symlink 指向的 `~/deploy/sp2-*`，其餘 `git worktree remove` |
| `host/deploygate.py` | ≤120 | 純函式 `verdict(info, svc, force_human, label_pid) -> (ok, code, message)`（D13）；CLI `python -m host.deploygate <svc> [--url U]`：`urllib` GET `/api/deploy`（3 s 逾時）＋ `launchctl print` 取 `label_pid` → `verdict`；exit 0＝ok、2＝拒絕、3＝不可達 |

**`deploygate.verdict` 規則（代碼穩定）**：
- `sim` → `ok`。
- `real`：`info is None` 且 `label_pid` 有值 → `owner_unreachable`（拒；訊息「人須在機器旁確認驅動器關閉，並以 `--force-human` 帶理由」）；`info is None` 且無 pid → `no_owner`（ok）；`power.state == "off"`，或 `state == "fault"` 且六顆 drives 皆 `"off"` → `ok`；其餘 → `drives_on`（拒）。`--force-human` 把拒絕轉為 ok，理由與 `who` 寫進 `deploy.log`；**沒有理由字串就不接受**。
- `camd`：real 的 `/api/deploy` 回報有球模式在跑 → `camera_in_use`（拒；P5 前恆 ok）。

- **測試**：`tests/test_deploy_gate.py`：`test_verdict_table`（上列每一列）、`test_unreachable_owner_refuses`、`test_force_human_logged_reason_required`。`tests/test_deploy_scripts.py`：`test_plist_templates_render_and_lint`（渲染到 tmp；`plutil -lint` 僅 macOS，其他平台 skip 並寫原因）、`test_sp2_host_waits_for_address`（以 `PATH` shim 的 `ifconfig`／`uv`、`SP2_WAIT_S=1`：exit 75、沒有 exec）、`test_sp2_host_execs_with_env`（shim `uv` 記 argv：`--machine real:/dev/x --rig crank-level`；sim 時**沒有** `--log`）、`test_install_refuses_real_when_gate_fails`、`test_deploy_script_never_kickstarts_real_without_gate`（靜態：real 分支內閘呼叫先於每個 `kickstart`）。`tests/test_repo_rules.py:42` 的 `suffixes` 加 `".sh"`（F17）。
- **驗收**：7 個測試檔綠；每個 `.sh` ≤ 300 行。
- **commit 邊界**：`deploy/ host/deploygate.py tests/test_deploy_gate.py tests/test_deploy_scripts.py tests/test_repo_rules.py`。**回滾**：`git revert`（檔案不影響 felix 現行服務，因為尚未安裝）。

### P4.2c **[felix]** — 狀態目錄骨架與第一次 sim 部署（不碰實機）

1. `mkdir -p ~/sp2-state/{env,tapes,links,runs,board,logs,run,calibration.history,legacy}`；寫 `env/sim.env`（`SP2_MACHINE=sim`）。校準檔由 P0.7 放（複製，不搬）。
2. `cd ~/project/max-physical-lab/stewart-platform-2-0 && git fetch && git pull --ff-only`（felix main 在 `7fb8fb62`；快轉安全：camsrv 用的是此 checkout 的 venv，這裡不跑 `uv sync`）。
3. **不搬現有部署目錄**（00-R28）：`git worktree move` 會讓 `~/deploy/sp2-live/.venv` 失效（console script 的 shebang 是絕對路徑），舊 `com.stewart2.twin` 的回滾、`uv run` 與 kickstart 都會壞。改為：新 sha 由第 4 步 `git worktree add` 另開 `~/deploy/sp2-<sha12>`；`~/deploy/sp2-live` 原地保留、`com.stewart2.twin.plist` 不動，直到 `com.stewart2.sim` 穩定 7 天（P4.5 才刪）；`~/deploy/sim` 這條 symlink 第一次就指向新目錄。
4. `sh deploy/deploy-felix.sh sim main`。第一次會 clone `sp2-56a18328` 的 assets，provenance 會判**過期**（曲柄改成 108.6：`cad/hardware.json:2`，commit `4da8a573`），所以腳本停在 exit 4 要求 `--build-assets`；`npm run assets` 背景跑約 1–3 小時（`phase: building`）。
5. build 完且 `--check` 過：`launchctl bootout gui/$(id -u)/com.stewart2.twin`（先放埠）→ `sh deploy/install.sh sim`（bootstrap `com.stewart2.sim` 在 8730），停機 ≤ 30 s；把手寫的 `com.stewart2.twin.plist` 移到 `~/sp2-state/legacy/`（**不刪**）。
6. **butler**：`~/butler/MANIFEST.json` 的 `stewart-platform-2-0.services`，把 `{"id": "com.stewart2.twin", "port": 8730}` 換成 `com.stewart2.sim` 8730，另加 `com.stewart2.backup`（無埠；`pstate.py:144` 接受）；修 `note`；再 `bpush` 與 `pcheck stewart-platform-2-0`。（在 oscar 改 butler，felix 上只是指標。）
- **驗收**：`curl -s http://<felix>:8730/api/deploy \| jq -r .sha` == 部署時 `git rev-parse --short=12 origin/main`（D1）；`launchctl list \| grep com.stewart2.sim` 有 pid、last-exit 0；oscar 開得了 `/control.html`；`deploy.log` 有 `{"svc":"sim","sha":…,"prev":"56a18328…","phase":"live"}`；`pcheck` 綠；第二次部署（assets 已新）≤ 5 分鐘。
- **回滾**：`launchctl bootout gui/$(id -u)/com.stewart2.sim && launchctl bootstrap gui/$(id -u) ~/sp2-state/legacy/com.stewart2.twin.plist`（舊 plist 仍指 `~/deploy/sp2-live`，該目錄與其 `.venv` 從未被搬動，所以這條回滾真的可行）；之後的 sim 版本回滾＝`deploy-felix.sh sim <prev>`（symlink 指回舊 `sp2-<sha12>`）。

### P4.2d **[felix]** — 備份與日誌

`sh deploy/install.sh backup`；第一次手動 `launchctl kickstart gui/$(id -u)/com.stewart2.backup`。驗證閘：
1. `/Volumes/TOSHIBA EXT/sp2-state/MANIFEST.sha256` 與來源相符；
2. 第二次 dry run（`rsync -rtn`）列出 0 個檔——exFAT mtime 粒度若造成重複複製，改 `--size-only`＋sha 清單（G-X1）；
3. 截斷後下一次 stderr 寫入是從小檔案開始（驗證 launchd 以 `O_APPEND` 開檔；否則改為只在重啟時輪替，G-L1）。
舊 `~/Library/Logs/stewart2-twin.*.log`（52 MB＋7 MB）由 P4.5 封存到冷藏碟。**回滾**：`install.sh backup --uninstall`。

### P4.3a — hw-console PR，再升 pin（無相依，可提前）

在 `max-physical-lab/hw-console`（commit、push、PR、合併）：
- `hwc/run.py:129-141 write`：改寫 `path.with_suffix(".json.part")` 再 `os.replace`。
- `hwc/run.py:165 write_index`：暫存名改 `f"index.json.{os.getpid()}.{threading.get_ident()}.tmp"`（修 F7）。
- `hwc/run.py:143-156 _index_entry`：`schema != "hwc.run/1"` 的 dict 標 `invalid: "<_old_format 的原因>"`（頁面已把 invalid 項停用：`hwc/web/replay/page.js:88`）；並在 `meta.kind` 是字串時加 `"kind"` 欄（索引為加欄、不在 hwc/1 線上格式內）。
- `hwc/web/replay/page.js:133`：`const u = new URL(location.href); u.searchParams.set('run', name); history.replaceState(null, '', u);`，保留 `?vs=`（F8）。
- hw-console 測試：`test_write_is_atomic_on_failure`（monkeypatch `os.replace` 丟例外 → 舊檔完好、沒有 `.part` 殘留）、`test_index_two_writers`（兩行程各寫 50 次，`index.json` 隨時可解析）、`test_index_marks_wrong_schema`、node 測試 `replay_url_keeps_params`。
- 本 repo：`uv lock --upgrade-package hwc`（`pyproject.toml:100`）；`test:changed` 會選 `SELECTED_BY = ("hwc-dependency",)` 的測試；duck-sim 保留自己的 pin（不強制升）。
- **驗收**：hw-console 4 個新測試綠；本 repo `npm run test:changed` 綠；`closure-guard` 0（只動 `pyproject.toml`／`uv.lock`；確認這兩者不在 closure：它們不是 `.py`，closure 只算 import 圖）。
- **commit 邊界**：hw-console 一個 PR；本 repo 一個 commit（`pyproject.toml uv.lock`）。**回滾**：本 repo `git revert`（pin 回 `950c360`）；hw-console 的 PR 保留（行為修補向下相容）。

### P4.3b — `host/tapes/tape.py`、`host/tapes/tapeout.py`（`sp2.tape/1`；`host/legs/record.py` 搬家）

> **排程變更（00-R13）**：P4.3b 與 P4.3d 移到 **P3.5 之前**並放進關鍵路徑（bring-up 錄製 `calrun.record` 要寫 tape、由 `Run.from_tape` 匯出，13 §B）。兩者不依賴 P1.10 之後的任何東西。

**檔案**：增 `host/tapes/tape.py`（≤250）、`host/tapes/tapeout.py`（≤160）、`tests/test_tape.py`、`tests/fixtures/tape0/{scalar_to,no_mode,proto_latest}.jsonl`；改 `host/legs/record.py`（變 ≤15 行 re-export shim，P4.5 刪）、`host/legs/run.py`、`host/legs/engine.py`、`tests/test_legs_record.py`（搬成 `tests/test_tape.py` 的一部分）、`tests/test_legs_pure.py`（N4／D4）、`tests/test_real_no_sim_imports.py`。

- **搬**：`host/legs/record.py` 的 `RunWriter`、`create`、`line`、`close`、`join`、`append_stat`、`Recording`、`read`、`command_hash`、`DT`（`host/legs/record.py:27,33-163`）原樣搬到 `host/tapes/tape.py`，byte 輸出不變；`stat_of`／`command`／`recording_hash` 留給 P4.3c 搬去 `tapestat`（shim 暫時轉呼叫，避免半途斷）。
- **新增（`host/tapes/tape.py`）**：`SCHEMA = "sp2.tape/1"`、`LEGACY = "sp2.tape/0"`；`Recording` 加 `events: list[dict]`、`schema: str`；`read(path)`：加入 `event` 行與 §8.3 的 tape/0 正規化；`header(run_kind, *, channels, **fields) -> dict`；`provenance(*, machine, rig, scale, hz, fw, cfg) -> dict`（扁平鍵，`git` 為 `source.provenance.commit()` 整串，N1；`calibration_*` 來自 `calibration_identity()`；`host_role` 以 `deploy/endpoints.json` 的 ip 對本機位址判 `felix`／`oscar`；`robot_hash`、`rig_sha`（`paths.rig_json()` 的 sha256）、`crank_mm`（`cad/hardware.json` 的 `crank_len`））；`calibration_identity() -> dict`（取代 `host/legs/run.py:30` 與 `host/served/realrecord.py:138`，F6；P0 後委派 `calstore.identity()`，之前用 `hashlib.sha256` 讀 `paths.calibration_path()`）。
- **新增（`host/tapes/tapeout.py`）**：`write_run(path, header, run, *, trim, loop, ended, sent=None) -> Path`（§P4.3d 的批次寫入器）、`LEGS_CHANNELS`、`SCRIPT_CHANNELS`。
  `LEGS_CHANNELS = {"tick": [{"name":"theta_cmd","shape":[6],"unit":"deg","frame":"leg theta"}, {"name":"theta_read","shape":[6],"unit":"deg","frame":"leg theta"}, {"name":"c_deg","shape":[6],"unit":"deg","frame":"crank (sent)"}, {"name":"r_deg","shape":[6],"unit":"deg","frame":"crank (read, raw encoder)"}, {"name":"g474_t","shape":[6],"unit":"s","frame":"G474 clock"}, {"name":"state","shape":[],"unit":""}, {"name":"drives","shape":[6],"unit":""}, {"name":"fault","shape":[],"unit":""}, {"name":"phase","shape":[],"unit":""}, {"name":"prog","shape":[],"unit":"s"}, {"name":"rate","shape":[],"unit":""}]}`。
- **呼叫端**：`host/legs/run.py:21,62-70`：`Run.begin` 的 `RunWriter.create` 與 header 改成 `tape.header("legs-run", channels=LEGS_CHANNELS, wall=…, t=…, to=…, …)`，目錄用 `paths.tapes_dir()`；`host/legs/engine.py:99-101` 不再自己組 `git, calibration_sha, machine, scale, hz`（由 `provenance()` 給）；`engine.py:49 self.git` 與 `:23,88 calibration_sha` 刪除。P1.7 若已落地，這些編輯改在 `host/crankrig/{run,engine}.py`。
- **測試**：
  - `tests/test_legs_record.py` 的 3 個測試（`test_run_writer_lines_are_byte_identical_to_the_old_format`、`test_run_writer_never_blocks_the_tick_and_counts_drops`、`test_unknown_header_and_end_keys_are_ignored`）搬到 `tests/test_tape.py`、改 import `host.tapes.tape`；寫入器的 byte 輸出不變。
  - 新：`test_v0_files_read_as_tape0`（三個 fixture 是**手工節錄**自 felix 真 header 的 3–5 行，不整檔複製進 repo；斷言 `schema == LEGACY`、`len(header["to"]) == 6`、`header["mode"] in {"arrive","roundtrip","traj"}`、`end["dropped"] is None`）；`test_header_provenance_single_builder`（`header()` 鍵 ⊇ `{schema, run_kind, channels, git, calibration_sha, machine, rig}`；`git grep "def calibration_sha"` 只剩 `host/tapes/tape.py`）；`test_tape_module_imports_no_sim`（subprocess：`mujoco`、`coal`、`scipy`、`numba` 都不在 `sys.modules`）；`test_write_run_is_exclusive_and_atomic`（見 P4.3d）。
  - `tests/test_legs_pure.py`：import 改 `from host import tape, tapestat`，`REAL` fixture 的斷言不變。
  - `tests/test_real_no_sim_imports.py:10` 的 `MODULES` 加 `"host.tapes.tape", "host.tapes.tapeout"`（`host.tapes.tapestat` 於 P4.3c 加）。
- **felix 重驗 F1c（〔◇〕轉〔✔〕）**：動工前在 felix 跑 `cd ~/tmp/sp2/runs; for f in run-*.jsonl; do head -1 "$f"; done | jq -s '{n:length, mode:(map(select(has("mode")))|length), list_to:(map(select(.to|type=="array"))|length), git:(map(select(has("git")))|length)}'`，把結果寫進 commit message；與 F1c 不符就先擴充正規化規則再往下。
- **驗收**：上列測試綠；`host/tapes/tape.py` ≤ 250 行、`host/tapes/tapeout.py` ≤ 160 行；`closure-guard` 0；舊 import 路徑 `host.legs.record` 仍可用（shim 測試：`tests/test_tape.py::test_legs_record_shim_reexports`）。
- **commit 邊界**：上列檔案。**回滾**：`git revert`（寫入器 byte 輸出不變，舊檔與舊 reader 不受影響）。

### P4.3c — `host/tapes/tapestat.py`；`gap`、`frf`、`replay` 遷移

**檔案**：擴充 `host/tapes/tapestat.py`（≤250；P2.4a 已建立並讓 `runstat` 成 shim，本步只加法，11-C1、10-C7；若 P2.4a 未到則由本步建立）、`tests/test_tapestat.py`；改 `host/legs/gap.py`（92→≤80，只剩 CLI）、`host/legs/frf.py:18,20`、`host/legs/replay.py`（71 行）、`host/legs/engine.py:21,115-117`、`host/legs/safety.py:63,95`、`host/legs/runstat.py`（變 shim）、`host/legs/record.py`（shim 補轉呼叫）、`host/legs/__init__.py:10`、`tests/test_legs_pure.py`、`tests/test_legs_protocol.py:8`。

- **`host/tapes/tapestat.py`**（併入 `runstat`、`record.stat_of`／`command`／`recording_hash`、`gap.table`／`_row`／`append_ledger`）：
  - `WHICH = {"commanded": lambda x: x.get("theta_cmd") is not None, "running": lambda x: x.get("phase") == "running" and x.get("theta_cmd") is not None}`；`ticks(rec, which="commanded")`：**唯一的 tick 選擇器**（修 `host/legs/record.py:138`（任何有指令的 tick）與 `:144`（只算 `phase == "running"`）不一致：呼叫端必須點名）。
  - `stat(t, cmd, read)`：與 `host/legs/runstat.py` **逐字相同**（`MIN_PEAK = 10.0`、`MAX_DELAY = 0.060`）；`stat_of(rec, which="commanded")`。
  - `command(rec, dt=DT)`：用 `running` ticks；`u = np.arange(round(pr[-1]/dt) + 1) * dt`，`np.interp` 自然夾住 → **保留最後一個樣本**（修 `host/legs/record.py:148 np.arange(0, pr[-1], dt)` 漏最後一點）。
  - `identity(rec) -> {"cmd_sha1": header.cmd_sha1 or command_hash(command(rec)), "cmd_root": header.get("replay_of") or <cmd_sha1>}`。
  - `lossy(rec) -> bool | None`：`end.dropped > 0` 或有 `end.write_error` → `True`；tape/0（`dropped` 未知）→ `None`。
  - `table(rows)`、`ledger_row(rec, stat, ident)`、`append_ledger(path, rows)`；`LEDGER = lambda: paths.state_dir() / "legs-ledger.jsonl"`（現在 `gap.py:75` 的 `--ledger` 沒有預設）。
- **`host/legs/gap.py`**：只剩 CLI；「同一個指令」比對 `cmd_root`（重播的重播保持同根）；每列印 `lossy` 或 `drops unknown (tape/0)`；`--ledger` 預設 `LEDGER()`，另有 `--no-ledger`。
- **`host/legs/frf.py:18,20`**：`from host import tape`；`FS = 1/tape.DT`；演算法不變（`host/frf.py` 不動）。
- **`host/legs/replay.py` → `host/crankrig/replay.py`**（P1.7 後）：改走 `host.client` 的 `legs.run` 動詞（P1.7 的詞彙），不再直接 HTTP 打 :8740（現況 `replay.py:21-24 call`）。body：`{traj: command(rec), dt: DT, peak, gate, cmd_sha1: command_hash(traj), replay_of: identity(rec)["cmd_root"]}`——**修標籤**：`cmd_sha1` 是「實際送出位元組」的雜湊，血統放 `replay_of`（現況 `replay.py:36` 把原 run 的 `recording_hash` 當標籤，所以是謊報）。`host/legs/safety.py:63,95`（或 `crankrig` 後繼）接受並寫 `replay_of`（40 位 hex）進 header。P1.7 未到時，仍在原地用 HTTP，但同樣改雜湊語義。
- **`host/legs/engine.py:21,115-117`**：`tapestat.stat`。`host/legs/runstat.py` 留 shim 到 P4.5。
- **測試**：`tests/test_legs_protocol.py` 的 FRF 案例不改且結果須**位元相同**（證明 `frf` 沒被動到）；新 `tests/test_tapestat.py`：`test_command_keeps_final_sample`（N 個 DT 樣本的 traj → `len(command) == N` 且 `command[-1] == traj[-1]`，容差 1e-12）、`test_stat_tick_set_is_named`（有暫停 tick 的 recording：`stat_of(which="running")` ≠ `stat_of()`，兩者各有文件）、`test_replay_label_is_hash_of_sent_bytes_with_root`、`test_gap_same_root_no_warning_different_root_warns`、`test_lossy_none_for_tape0_true_for_dropped`、`test_runstat_equivalence`（固定隨機輸入，`tapestat.stat` 與舊 `runstat.stat` 每鍵 `==`）。`tests/test_legs_pure.py:33-51` 的 runstat 案例改打 `tapestat.stat`。`tests/test_real_no_sim_imports.py:10` 加 `"host.tapes.tapestat"`。
- **行為變更（旗標）**：執行路徑的 `command_hash` 多一個樣本所以值會變。felix 上沒有任何已存的 `cmd_sha1`（F1b：git 鍵 0 份，原型 tape 無 `cmd_sha1`），所以不會斷；legs-run 重播多持續一個 DT（5 ms）。`test_legs_pure.py:65-72` 是關係式斷言，不受影響；`:72` 的 `len(half) > 1000` 要在改完後確認仍成立。寫進 commit message。
- **驗收**：上列測試綠；`git grep -n "runstat" -- '*.py'` 只剩 shim 與 `tapestat` 自己；`closure-guard` 0。
- **commit 邊界**：上列檔案。**回滾**：`git revert`（舊 shim 轉回舊實作）。

### P4.3d — 服務中機器的 run 寫 tape；`Run.from_tape`；`realrecord` 瘦身

**檔案**：改 `host/served/realrecord.py`（156→≤220）、`host/tapes/runlog.py`（151→≤230）、`host/served/realcmd.py:94`、`host/safety/certify.py:122-124`（`save_run` 呼叫處，行為不變）、`tests/test_real_scripts.py`、`tests/test_real_no_sim_imports.py`；增 `tests/test_ident_from_tape.py`。

- **`host/served/realrecord.py`**：
  - 頂層只留 `re`、`time`、`pathlib`、`numpy`、`host.tapes.runlog.Recorder`、`host.tapes.tape`、`host.paths`；把 `from . import certify, hostframe, robotjson`（`:33`）、`from .host import ZERO, Host`（`:34`）、`from .record import FPS, OUT, run_doc, setpoint_joints`（`:35`）、`from balance import joints`（`:26`）、`from hwc import run`（`:24`）移進 `document()` 與 `make()`（F4）。`host.served.reallive` 經 `hostframe` 的 import 仍屬 P1.8 的問題，不在此修。
  - `Recording.__init__`（`:48-56`）：`paths.tapes_dir()/f"{name}.tape.jsonl.gz"` **或** `OUT/f"{name}.json"` 任一存在就拒（同一條規則，D11）。
  - `make()`（`:123-135`）：(1) `tapeout.write_run(tapes_dir/…, tape.header("script", channels=SCRIPT_CHANNELS, machine=…, rig=…, scale=…, hz=meta.get("rate"), fw=…, cfg=…, name=…, label=…, script=…, params=…), run, trim=…, loop=meta.get("loop"), ended=…, sent=sent)`，`O_EXCL`，撞名大聲失敗並回報頁面；(2) `doc = document(...)`，`meta |= {"kind": "script", "tape": {"file", "sha256"}, "machine": …}`；(3) `hwcrun.write`（P4.3a 後原子）→ `write_index`。
  - **刪** `unique()`（`:114-120`；建構子的拒絕已涵蓋）；**刪** `host/served/realcmd.py:94 meta["hz"]`，只留 `meta.rate`（`realrecord.py:68`）；`calibration_sha()`（`:138-141`）→ `tape.calibration_identity()`。
  - `SCRIPT_CHANNELS`（`host/tapes/tapeout.py`）：tick `t`（host s）、`sent`[6] rad（曲柄）、`setpoint`[6] mm/deg、`stamp`[6] G474 s、`theta` s、`read_q`[6] rad（編碼器原值）；事件 `frame` `{t_ready, t_exp, px: [[x,y],…] | null}`（`t_exp` 對應 `Run.frame_truth_t`，real 為空）、`health` `{t, core:{FIELDS+BUS_FIELDS: int}, leg:{LEG_FIELDS: [6 ints]}}`。
- **批次寫入、零 tick 成本**：`write_run` 在 certify worker 內執行（`host/safety/certify.py:122-124 save_run → realrecord.make`），與目前產生衍生檔同一處；`Recorder` 本來就把整份 run 留在記憶體（`host/tapes/runlog.py:125-151`），沒有串流 sink（捨棄 T6 的 `Recorder.sink`）。NaN → `null`。
- **`host/tapes/runlog.py`**：`@classmethod Run.from_tape(path) -> Run`：從 tick 行重建 `tick_t, sent, setpoint, stamp, theta, read_q`；從 `event.frame` 重建 `frame_t`、`frame_px`（`px` 為 list → `(k,2)` 陣列或 `None`）、`frame_truth_t`；從 `event.health` 直接組 `Health(True, t, core, leg)`（欄位式陣列，N18，dtype `uint32`，無 health 事件則 `Health.absent()`）；`meta` = header 去掉行鍵；`exact = True`。`Run.load`（npz）留作舊格式與 sim dossier 的讀取。**順手修** `host/tapes/runlog.py:97`：`frame_truth_t` 缺檔時 `np.zeros(0)`（`d["frame_truth_t"] if "frame_truth_t" in d.files else np.zeros(0)`）。
- **測試**：新 `tests/test_ident_from_tape.py`：`test_run_roundtrips_like_npz`（含 NaN、`px` 為 `None` 的幀、有 health 的合成 Run → `write_run` → `from_tape`，與 `Run.save`→`Run.load` 逐陣列 `np.array_equal(equal_nan=True)`，`frame_px` 逐幀相等，meta 鍵相符；D12）、`test_health_absent_roundtrip`、`test_npz_without_frame_truth_loads`。`tests/test_tape.py::test_write_run_is_exclusive_and_atomic`（`.part` 後 `os.replace`；已存在最終名 → `FileExistsError`）。`tests/test_real_scripts.py:97-123` 的錄製路徑：改用 `monkeypatch.setenv("SP2_STATE_DIR", tmp_path)`（取代 `:98` 的 `setattr(realrecord, "OUT", …)`），斷言 tape 與 doc 兩個檔都在、`doc.meta.tape.sha256` 等於 tape 的 sha；新增 `test_record_name_refused_if_either_exists`（只有 tape 沒有 doc 也拒）。`tests/test_real_no_sim_imports.py:10` 加 `"host.served.realrecord"`。
- **emu 先行驗證**（felix lane：`sh tools/run.sh 2 …`）：`host.server --machine emu 8711` ＋ `host.client --hub emu:8711 run excite --record emu-p4-check`（`--hub` 取代舊 `--url`，12 §5）。驗收：兩個檔都寫出；`test_emu_record_tape_matches_run`（標 `slow`；用 `certify.worker` in-process 並以 hook 留下 Run）：`Run.from_tape(tape)` 對照記憶體 Run（D12 的標準）；`document(Run.from_tape(tape))` 與已存的 doc **位元組相同**；錄製路徑在 3 次 run 內，tick p99 遲到相對 `meta.loop` 改前基準增加 ≤ 1 %（寫入在 worker，預期 ≈ 0）。G-T1：記錄 60 s run 的 tape 大小（估 ≈ 4 MB gz）。
- **驗收**：同上；`host/served/realrecord.py` ≤ 220 行、`host/tapes/runlog.py` ≤ 230 行；`test_real_no_sim_imports` 綠（含 `host.served.realrecord`）。
- **commit 邊界**：`host/served/realrecord.py host/tapes/runlog.py host/served/realcmd.py host/tapes/tapeout.py tests/test_real_scripts.py tests/test_ident_from_tape.py tests/test_real_no_sim_imports.py`。**回滾**：`git revert`（舊 npz／doc 讀寫不變）。

### P4.3e — `host/tapes/tape_export.py`（tape → `hwc.run/1`）

≤ 250 行；離線 CLI，可 import 重模組：`uv run python -m host.tapes.tape_export <tape> [-o runs_dir] [--name N]`，依 `run_kind` 分派（tape/0 視為 `legs-run`）：
- `script` → `realrecord.document(rig, Run.from_tape(p), trim=end.trim, …)`（原封重用）。
- `legs-run` → `q` = home q（`hostframe` 的 home 關節），每腿關節 `A`（`host/record.py:10` 的順序 `[A, Rc, R1, Rr, R2, R3]`）設為 `radians(r_deg)`，經 header 的 `zero_deg`、`turns`（與 engine `theta()` 同法，`host/legs/engine.py:55-57`）換算；`base` = home 姿態；`extra` = `theta_cmd`、`theta_read`、`err` = read − cmd(t − D)（D 取 `tapestat.stat`），皆 [6]×每樣本，200 fps；`meta` = `{kind: "tape-legs", machine, tape: {file, sha256, schema}, stat, identity, lossy, header 子集}`。
- **開放驗證閘 G-E1**：信任 legs 的繪製前，曲柄角映射必須以一份 tape 對 `engine.theta()` 做數值比對（對 `theta_read` ≤ 0.01°）。通過前 `meta.drawn = "unverified crank mapping"` 並由頁面顯示。
- **不批次轉換**：使用者挑要看的。在 felix 跑（`felix 'cd ~/deploy/sim && uv run python -m host.tapes.tape_export ~/sp2-state/tapes/legacy/run-….jsonl'`），每份數秒。
- **測試**：`tests/test_tape_export.py`：`test_legs_tape0_exports_valid_doc`（fixture tape0 → `hwc.run.check(doc, robot) == []`）、`test_script_tape_export_equals_realrecord_doc`、`test_unknown_run_kind_refused_with_list`。
- **驗收**：felix 上抽樣 10 份舊 tape（5 份純量 `to`、5 份 list `to`）全部匯出且 `check()==[]`，載入 `/replay.html` 無 console 錯誤（agent 預覽、人眼確認〔規則 4〕；截圖存 `docs/process/NN-replay-tape-legs.jpg` 並在 `docs/process/README.md` 加一行〔規則 5〕）。
- **commit 邊界**：`host/tapes/tape_export.py tests/test_tape_export.py docs/process/…`。**回滾**：`git revert`。

### P4.3f — 回放頁：kind 註冊表與 `?vs=` 比較

- 新 `web/replay/kinds.js`（≤ 200 行）：`export const KINDS = { 'sim-ball': simBall, script, 'tape-legs': tapeLegs }`；`kindOf = (run) => run.meta?.kind ?? 'sim-ball'`（既有 10 份沒有 kind 的 sim run 照常）；`kindFor = (run) => KINDS[kindOf(run)] ?? generic`（`generic`：有 `extra.setpoint_joints` 就畫 ghost，facts = label＋`meta.ended`，**永不丟例外**）；每個 kind：`{ load(run, ctx, parts) -> string|undefined, frame(s, run, parts) }`。
- `web/replay/main.js`（100 → ≤ 90）：`onLoad`／`onFrame` 經 `kindFor(run)` 分派；`:52`、`:77` 的 `script` 分支搬進 `kinds.js`；sim-ball 本體（`:61-72`、`:83-93`）成為 `simBall`；`m.hits`（`:68`）只在 `simBall` 內讀（修 N16 的丟例外）。
- `host/record.py` 的 `record()` 與 `rally/record.py` 在寫檔時設 `meta.kind = "sim-ball"`。
- 新 `web/replay/compare.js`（≤ 150 行）：讀 `?vs=`（P4.3a 保證它留在 URL）、抓 `./runs/<vs>.json`、以 `hwc/web/replay/run.js` 的 `runProblem` 驗；以 `makeGhost(ctx, {tint: '--stage-compare'})` 建第二個 ghost（需要 P2.1 把 `web/control/ghost.js:48,66` 的單一 token 參數化）；每幀在 `s.t` 取樣 B（線性、夾端）並擺放；facts 列顯示 `Δdelay`、`Δrms`、`Δmax`（兩份 `meta.stat`）；兩份 `identity.cmd_root` 不同時印「not the same command」警告（與 `gap` 同規則）；B 的 `runProblem` 不過 → 回報原因，A 照播。
- **crank-level 的畫法**：取向見 §11.2（建議 B：模型停在 home，加 6 條帶圖畫 cmd vs read 與每腿誤差，選中腿在時間 t 高亮）。
- **測試（node）**：`tests/replay_kinds.test.mjs`：`unknown kind falls back to generic and does not throw`、`missing meta.kind is sim-ball`、`script kind needs no metrics`、`tape-legs plots six legs`；`tests/replay_compare.test.mjs`：`vs sampled at s.t`、`different cmd_root warns`、`vs that fails runProblem is reported, A still plays`。皆用 `tests/fake_dom.mjs`（同 `tests/replay_wall.test.mjs`）；`tests/web_imports.test.mjs` 已涵蓋 import 冒煙。
- **驗收**：10 份 sim run 不變（每個 kind 各一張人眼截圖）；一份匯出的 `tape-legs` 與一份 emu `script` run 能播；`?run=A&vs=B` 重新整理後仍在（需 P4.3a）；`tsc`（`npm run lint`）對 `kinds.js`／`compare.js` 零錯。
- **commit 邊界**：`web/replay/{kinds,compare,main}.js host/record.py rally/record.py tests/replay_*.test.mjs`。**回滾**：`git revert`。

### P4.4 **[felix]** — `tools/sp2migrate.py`（複製並驗證；P1.10 之後）

`tools/sp2migrate.py`（≤ 200 行，stdlib）＋ `tests/test_sp2migrate.py`；執行：`uv run python tools/sp2migrate.py --src ~/tmp/sp2 --dst ~/sp2-state [--dry]`。

| 來源 | 目的 |
|---|---|
| `runs/run-*.jsonl` | `tapes/legacy/` |
| `runs/link-*` | `links/legacy/` |
| `runs/zero-unbounded.json` | `legacy/zero-unbounded.json`（P0.5 的 `trim_pending` 匯入它） |
| `board/*` | `board/` |
| `up_reference.json` | `legacy/` |
| `manifest.json`（11-28 整理紀錄） | `legacy/tidy-manifest.json` |

- 每個檔：`/bin/cp -c -p`（APFS clone；失敗退回 `shutil.copy2`），再比來源與目的的 sha256。剩餘空間 < 2× 來源就拒絕開始（F2：felix 剩 50 GiB，來源 ≈ 5.5 GB，充裕）。**跳過**（回報 `open`）修改時間 < 120 s 的檔，或最後一行不是 `end`／`stat` 的 tape。
- 寫 `~/sp2-state/MANIFEST.sha256` 與 `~/sp2-state/migrate-<utc>.json`（`{files, bytes, mismatches, skipped:[…]}`）。**絕不修改來源**。
- **測試**：`test_copy_verify_counts_and_hashes`（tmp 樹仿 F2 的形狀，含 `.raw.N` 與 `zero-unbounded.json`）、`test_open_file_skipped`、`test_never_writes_source`（來源 chmod 唯讀仍成功）。
- **驗收（F2 數字）**：163 份 tape、102 份 link、1 份 zero、board 樹；位元組總數與 `du` 相符；`mismatches == 0`。接著在 felix `sh tools/run.sh 1 uv run python -c …` 以 `tape.read` 讀 163 份複本：0 例外、`schema == "sp2.tape/0"` 共 163。
- **封存（不刪）**：`tar -czf "/Volumes/TOSHIBA EXT/project-archive/stewart-platform-2-0/tmp-sp2-<date>.tar.gz" -C ~/tmp sp2 --exclude sp2/z-wt --exclude sp2/board-wt`＋`.sha256` 旁檔（F13 先例）。壓縮前約 5.5 GB。
- **commit 邊界**：`tools/sp2migrate.py tests/test_sp2migrate.py`。**回滾**：`rm -rf ~/sp2-state/{tapes,links}/legacy`（來源未動）。

### P4.5 — 刪孤兒；進入點註冊表測試

**每個刪除的第一個動作**：用 `git grep` 重驗零引用（F9 的 〔◇〕 項），結果貼進 commit message。

**repo（可由 git 還原，免問）**：
- 刪 `host/legs/record.py`、`host/legs/runstat.py` shim：`git grep "legs.record\|legs import record\|runstat"` = 0 後。
- 刪 `bench/limits_plot.py`（F9）。
- 刪 `bench/oscillation.py:14-17 trajectory`：先核對它與 `bench/lab_trajectory.reference` 數值相同；`tests/test_bench_oscillation.py:10,15` 改用 `reference`。
- `web/control/pace.js` 移到 `tools/pace.js`；`tests/pace.test.mjs:4` 與 `tools/ghostlat.mjs:14` 的 import 跟著改；`docs/architecture.md:126` 的引用更新。
- **保留** `balance/sweep.py`（F9）。
- **新增** `tests/test_entrypoints.py`（`SELECTED_BY = ("*.py","*.sh","docs/entrypoints.md","deploy/*")`）：
  - `test_every_listener_is_registered`：非測試模組中符合 `run_app\(|HTTPServer\(|serve_forever\(|TCPSite\(|serial\.Serial\(|SerialTransport\(` 的檔集合（〔✔〕現況 11 個：`bench/{bridge,fwlog,jog,jog_http}.py`、`host/{legs/daemon,linkio,machsel,server}.py`、`tools/clouddash/server.py`、`vision/{camd,latency}.py`）必須等於 `deploy/entrypoints.json` 的 `modules` 鍵。registry 的 `role ∈ service|lab|tool|library`：`host/server.py: service`、`vision/camd.py: service`、`bench/jog.py: lab`、`bench/bridge.py: library`、`host/link/linkio.py: library`、`host/machsel.py: library`、`tools/clouddash/server.py: tool`、`ident/camlatency.py: tool`、`bench/fwlog.py: lab`、`bench/jog_http.py: library`、`host/legs/daemon.py`（P1.8 刪後移除）。
  - `test_entrypoints_doc_names_every_service_and_lab`：每個 `service`／`lab` 模組路徑都出現在 `docs/entrypoints.md`。
  - `test_doc_paths_exist`：`docs/entrypoints.md`、`docs/deploy.md`、`CLAUDE.md` 內每個反引號包住的 `path/with.ext` 都存在。
  - `test_no_orphan_entrypoints`（00-R25、00 §9 第 7 項）：repo 內每個 `if __name__ == "__main__"`（基準 189 個，`git grep -l '__name__ == "__main__"' -- '*.py' ':!tests'`）都在 `deploy/entrypoints.json`，帶 `role`、是否碰硬體與 `owner_check: true|false|"n/a"`；初值照抄 11 §2.O；碰硬體者 `owner_check` 必須為 true（13 §A3）。
  - `test_every_listener_is_registered` 的 regex 另加 `UsbSource\(`、`cv2\.VideoCapture\(`（相機開啟者，13 §A9）。
- `tests/test_repo_rules.py:42`：suffixes 加 `".sh"`（P4.2b 已做，這裡驗證沒有新 `OVER`）。
- `tests/test_closure_guard.py:125`：斷言 `closure-guard --count` 輸出 == `len(closure(ROOT, ROOTS))`（不寫字面值）；`tools/closure-guard.py` 加 `--count`（印一個整數即離開；該檔不在 closure）。

**oscar**：移除 `.claude/worktrees/vision-rehome`（分支 `skip-landing-rest` 已合併：`git merge-base --is-ancestor` 驗；只有 `web/assets` 是未追蹤產物）：`git worktree remove`，本機與 origin 刪分支；`worktree-vision-rehome` 同樣已合併則一併刪（記憶規則 cleanup-finished-sessions）。

**felix**：
- `sh tools/felix-gc.sh -n`，只對 `would:` 項執行 `sh tools/felix-gc.sh`；`busy:` 的是活的（D18）。
- `git worktree remove ~/tmp/sp2/z-wt ~/tmp/sp2/board-wt`：`lsof +D` 確認沒有行程以它們為 cwd，且 P1.10、P3.10 已完成。
- 刪已合併的 `bench-108` 分支。
- 刪 `~/tmp/sp2/*`、`~/tmp/camsrv.*` 與舊 plist：**只有 U9 在聊天中確認後**，且 P4.4 封存檔的 sha 在冷藏碟已核對。
- `com.butler.stewart`：U10，不碰。
- **驗收**：`git grep -n "host.legs.record\|legs/runstat\|limits_plot\|control/pace\|com.stewart2.twin\|sp2-live\|~/tmp/sp2"` 在 `docs/process/`、`docs/unify-plan/` 之外 0 命中；`tests/test_entrypoints.py` 綠。
- **commit 邊界**：repo 刪除一個 commit；`tests/test_entrypoints.py deploy/entrypoints.json tools/closure-guard.py tests/test_closure_guard.py` 一個 commit（兩者分開，便於回滾）。**回滾**：`git revert`；felix 檔案在使用者確認前不刪。

### P4.6 — 文件重寫（只寫規則與指標）

| 檔案 | 改動 |
|---|---|
| `docs/entrypoints.md`（51 行） | 重寫：欄位「我想 → 開 → 擁有者」；服務表由 `deploy/endpoints.json` 以 `uv run python -m host.paths table` 產生並貼入（`test_entrypoints.py` 檢查一致）；一台機器一個擁有者：`com.stewart2.real` :8731、`com.stewart2.sim` :8730；LAB 工具 `bench.jog` 127.0.0.1:8745 與獨占埠拒絕（P1.9）；錄製段：一個原始格式 `sp2.tape/1`（`host/tapes/tape.py`）、一個衍生 `hwc.run/1`（`host/tapes/tape_export.py`；sim 為 `host/record.py`）、分析 `host/tapes/tapestat.py`、`gap`／`frf` CLI。刪「felix 的 `~/tmp/sp2/`」整節（`:49-51`）、五套操作面重複行（`:37`）、8740 列（`:25`）。保留「撞名不要合併」（`:38`）與「延遲量不同東西」（`:39`），後者更新到 `tapestat` |
| `CLAUDE.md` | `:8`：曲柄 → 「曲柄長度以 `cad/hardware.json` 的 `crank_len` 為準（STEP 重匯前的替身）」，不重複寫 108.6；`:41`：「155 檔」→「簽章 closure（實數：`tools/closure-guard.py --count`）」；`:58`（Playground）：部署文字 → 「部署＝`sh deploy/deploy-felix.sh <svc> <sha\|main>`（見 `docs/deploy.md`）；狀態目錄 `~/sp2-state`」；`:66` 結尾刪「即時 `twin` 的家是 felix，現在停著」；日常流程表加 `uv run python -m host.tapes.tape_export`、`host.legs.gap`（tapes）、`host.server --check` |
| `README.md:24,41` | `:24` URL 指向 endpoints；`:41` 曲柄欄指向 `cad/hardware.json` |
| `docs/mechanism.md:31` | 曲柄長列：「以 `cad/hardware.json` 的 `crank_len` 為準；STEP 內替身值 68.80 mm 已不是做出來的長度」 |
| `docs/architecture.md` | `:265`：整段改寫（D5）——**不採 `tailscale serve`**（F15）、`sp2-host.sh` 等位址的原因（F3）；`:271`：`ExitTimeOut 60` 在 `deploy/launchd/*.plist.in`；`host/gate.py` 已不存在（閘在 `hwc/serve/gate.py`）；`docs/architecture.md` 現行文字未見此引用，動工前 `grep -n gate docs/architecture.md`，無命中則刪此句；mode 清單照 modereg（P1.4） |
| `docs/bringup.md` | §1.2：`current_ma`、calstore 歷史與簽核（P0）；歸零選項 C → board pipeline（P3）；資料在 `~/sp2-state` |
| `docs/workflow.md` | `:67`：刪「使用者的即時機器是 oscar 本機的 `twin`」與「現在停著」，連到 `docs/deploy.md` 的部署／回滾；`:26`：「155」→ 指向 `--count` |
| `docs/compute.md` | felix 段（`:127` 起）的服務清單改成指向 `docs/deploy.md` |
| **新** `docs/deploy.md`（≤ 150 行） | 狀態目錄（§8.1）；服務與 label；`deploy-felix.sh` 步驟與閘代碼（§8.6）；回滾；`install.sh`；備份與日誌輪替；camd 的 TCC（P3.10／U6）；「驅動器開著就不准 kickstart real」；sim 部署後冷啟動（D15）；MANIFEST／butler 同步（`bpush`） |
| `host/legs/__init__.py:10` | 模組清單更新（`runstat`→`tapestat`、`record`→`tape`） |
| `tools/closure-guard.py:2`、`tools/lint.sh:18`、`tests/test_units.py:3` | 「155」→「簽章 closure（`--count`）」（N11，docstring 層級；`tools/closure-guard.py` 不在 closure） |

- **驗收**：`tests/test_entrypoints.py` 綠；以下精準樣式在 `docs/process/`、`docs/unify-plan/` 之外 **0 命中**（D7）：`現在停著`、`sp2-live`、`155 ?檔`、`~155`、`曲柄[^|]{0,24}68\.8`。
- **commit 邊界**：上列文件一個 commit。**回滾**：`git revert`。

### P4.7 — bench 衛生（無相依，可提前）

- `lab:15`：P4.1c 已做；若 P4.1c 未到，這裡先直接改成 `8745` 字面值，再由 P4.1c 換成 jq。
- 新 `bench/jog_guard.py`（≤ 60 行）：`allowed(headers, port) -> str | None`：要求 `Host` ∈ {`127.0.0.1:<port>`, `localhost:<port>`, `[::1]:<port>`}；有 `Origin` 時須 ∈ {`http://127.0.0.1:<port>`, `http://localhost:<port>`}；POST 另要求 `Content-Type: application/json`（逼瀏覽器先發 preflight，擋表單 CSRF）。`bench/jog_http.py` 的 `do_GET`（`:53`）與 `do_POST`（`:91`）開頭呼叫，不通過回 403 與原因。語義比照 `hwc.serve.access`，但不引入 aiohttp。
- `bench/jog.py:232-244 stop_all`：每顆 `self.brake(s)` 各自 `try`；收集失敗，`lab.fault` 帶清單，回傳 `stop sent to N/M; failed: …`（現況第一個 `OSError` 就停，其餘驅動器沒煞到）。
- `bench/{suite,tune,multi_tune,limits}.py` 的 `main()`（`suite.py:62`、`limits.py:119`、`multi_tune.py:60`、`tune.py:99`）：`try: … finally: rig.stop_all()`；`limits.py:72`：`bus = (rig.br.bus_states() or [None])[0]`，`None` 照實記錄。
- `bench/motor.html:38`：「位置讀取 400 Hz」→ 500 Hz（N5：`bench/lab_settings.py:4 READ_HZ = 500.0`）。
- **測試**：`tests/test_bench_jog_guard.py`：`test_foreign_origin_refused`、`test_rebound_host_refused`、`test_form_post_refused`、`test_loopback_json_ok`；`tests/test_bench_stop_all.py`：`test_one_failing_drive_does_not_stop_braking_others`（假 servo，第 2 顆丟 `OSError`，3 顆都被煞）、`test_cli_main_stops_on_exception`（4 個工具 parametrize，假 rig 在中途丟例外）；`test_motor_html_read_hz_matches_settings`（解析 `bench/motor.html` 的「位置讀取 (\d+) Hz」對 `bench.lab_settings.READ_HZ`）。
- **驗收**：新測試綠；`bench/jog_guard.py` 不 import aiohttp；`closure-guard` 0。
- **commit 邊界**：`bench/jog_guard.py bench/jog_http.py bench/jog.py bench/{suite,tune,multi_tune,limits}.py bench/motor.html lab tests/test_bench_*.py`。**回滾**：`git revert`。

---

## 10. 與其他 workstream 的介面

| WS | 介面 |
|---|---|
| P0 | `paths.calibration_path()` 先於 P0.1（P4.1a）；`tape.calibration_identity()` 委派 `calstore.identity()` → `{sha, rev, legacy}`；P0.7 寫 `~/sp2-state/calibration.json`；P0.5 的 `trim_pending` 匯入 `legacy/zero-unbounded.json` |
| P1.1 | `Session.view()` 餵 `/api/deploy.power`；新增 verdict 代碼 `deploy_pending` 與 loopback `POST /api/deploy/hold` |
| P1.2 | `legs.run` 動詞欄位 `cmd_sha1`、`replay_of` |
| P1.5 | `machsel.describe()` 由 `hello.machineInfo` 與 `/api/deploy` 共用 |
| P1.6 | 狀態膠囊顯示部署事實（§11.3） |
| P1.7 | `--rig`／`SP2_RIG`；`host/crankrig/{run,engine,replay}` import `host.tapes.tape`、`host.tapes.tapestat` |
| P1.8 | 把 `host.served.reallive` 加進 no-sim-import 測試；它仍需要 `hostframe` 的 import 瘦身（P4.3d 不處理） |
| P1.9 | `serial.owner` 放 `paths.run_dir()` |
| P1.10 | 用 `install.sh real` 與 `env/real.env` |
| P2.1 | `makeGhost(ctx, {tint})` |
| P2.2 | 模組名用 `host/shadow/wiretap.py`（不是 `tape.py`，避免撞名）；選配 `event:wire` |
| P2.7 | 不改 `gap.py`；新增 `host.twin.replay` CLI；殘差欄位在 P4.3c 由 `host/shadow/metrics` import 併入 gap |
| P3.2 | camd plist 範本、`paths.board_dir()`（`LEGSD` 狀態檔耦合已在 P1.8 移除） |
| P3.4 | boardcal 寫 calstore，不再寫 `board/*.json` |
| P3.7 | 移除 `skipwatch.LG` |
| P5 | 球模式 tape 用 `run_kind` `balance|catch|…` 與 `event:frame`；`deploygate camd` 檢查球模式 |
| butler | P4.2c 改 MANIFEST `services` 並 `bpush`；之後每次 label 變更重複 |

## 11. 取向待定（需要 2–3 張草圖再實作；U7、U11）

1. **兩份錄製並排（`?vs=`）**：(A) 第二個半透明 ghost（獨立 token 色）＋Δ 事實列；(B) 左右兩個 3D 視圖（兩個 WebGL context，較重且相機要同步）；(C) 只疊曲線、不畫第二個 ghost。**建議 A，加上既有 plot 面板疊 B 的曲線**：符合 U11「兩者都要」，成本是一個材質。
2. **crank-level tape（沒有頂板）怎麼畫**：(A) 全模型曲柄動、連桿與頂板凍在 home（會誤導，因為真實腿是分開的）；(B) 模型停在 home，6 條帶圖畫 cmd vs read 與每腿誤差，選中腿在時間 t 高亮；(C) 只有曲線，沒有 3D。**建議 B**：3D 當方位參考，資料由曲線承載。
3. **部署事實顯示在 playground 的哪裡**（P1.6 擁有膠囊）：(A) 機器膠囊的 tooltip：「REAL · crank-level · build 3ba6e417 · assets fresh · cal rev 7 (legacy)」；(B) System 面板一列；(C) 獨立 `/status` 頁。**建議 A＋B**：C 多一頁，與目標 3 相違。

## 12. 開放驗證閘

| ID | 問題 | 時機 |
|---|---|---|
| G-E1 | legs tape 曲柄角映射對 `engine.theta()`（≤ 0.01°） | P4.3e |
| G-L1 | launchd `StandardOutPath` 是否以 `O_APPEND` 開檔（影響複製後截斷輪替） | P4.2d |
| G-X1 | exFAT 上 `rsync -rt` 第二次是否 0 檔 | P4.2d |
| G-T1 | 60 s 服務中機器 tape（含 frame 與 health）的大小，估 ≈ 4 MB gz | P4.3d emu run |
| G-C1 | camd 在 launchd 下經 app bundle 的 TCC（U6） | P3.10 |
| G-F1 | felix 上 163 份 tape 的 header 鍵計數與 F1c 一致（正規化規則的完整性） | P4.3b 動工前 |
| ~~G-B1~~ | ~~bench 讀取頻率 400 vs 500 Hz~~ **已關閉**：`bench/lab_settings.py:4` 為 500.0（N5、D8） | — |

## 13. 已替使用者決定的事（每項一句理由）

1. **狀態目錄用 `~/sp2-state`，不用 `~/tmp/sp2`**：`~/tmp` 沒有人管，卻放著現行校準與唯一的真機歷史。
2. **綁 Tailscale IP＋等位址，不用 `tailscale serve`**：oscar 解析不了 `*.ts.net`（F15）。
3. **無 root 的輪替**：複製後截斷＋啟動時輪替，取代 `/etc/newsyslog.d`（F14）。
4. **備份經 launchd→`uv`**：只有 `uv` 持有冷藏碟的 FDA（F13）。
5. **assets 以 clone＋provenance 驗證，不預設重建**：重建要 1–3 小時（F12）。
6. **每個服務一條 symlink（`~/deploy/{sim,real,camd}`）**：sim 可前進而不碰 real（設計稿 ADR-09 只有一條 `sp2-live`）。**代價與不變式**（00-R15）：8730 與 8731 可能服務不同版本，所以 machine pill 並列兩個 hub 的 `sha`（讀對方 `/api/deploy`，13 §A7），不同就標警告；影子比較記下兩邊 sha；`deploy-felix.sh real` 的閘預設拒絕「real 比 sim 新」（建議政策：real 只能落後 sim、不能超前），可接受的落後幅度由使用者決定（**U16**）。
7. **閘讀 HTTP `/api/deploy`**：shell 可呼叫、不需租約、純函式好測。
8. **服務中機器的 tape 在 worker 批次寫**：零 tick 成本，Run 本來就在記憶體。
9. **扁平 provenance 沿用舊鍵名**：舊 reader 照用。
10. **tape/0 只在 reader 正規化、不改寫**：163 份真機檔不可取代。
11. **`dropped` 未知就是 `None`，不是 0**：原型從沒計數。
12. **`cmd_root` 血統＋實際位元組雜湊**：修重播標籤謊報，同時保留「同意圖」比較。
13. **兩個 FRF 估計器分開**：演算法不同，沒有數值 A/B 不合併。
14. **原子寫與索引競態在 hw-console 上游修**：共用碼的正確位置，pin 程序已存在。
15. **進入點 registry 放 `deploy/entrypoints.json`、只管監聽者與序列埠擁有者**：189 個 CLI main 是噪音。
16. **closure 檔數、曲柄長度不寫進散文**：單一真相（`--count`、`cad/hardware.json`）。
17. **`balance/sweep.py` 保留**：它不是孤兒（F9）。
18. **`/api/deploy` 另給 `sha`／`dirty`**：`commit()` 是 `git describe` 整串（N1），比對需要純 sha。
19. **`host/tapes/tape.py` 與 `host/tapes/tapeout.py` 分檔**：預留到 300 行上限的餘裕（D10）。
20. **`.sh` 納入 300 行規則**：現況最大 296，零成本（F17）。

## 14. 風險與回退

| 風險 | 緩解／回退 |
|---|---|
| 第一次 main 部署需要 1–3 小時 assets 重建（曲柄改 108.6） | `--build-assets` 以 lane 背景 job 跑；期間 sim 仍在 `56a18328`；失敗不影響現行服務 |
| `kickstart -k` 競態：部署窗口內有人上電 | 閘 2＋P1.1 `deploy_pending` 120 s 保持；韌體對靜默 PC 250 ms 即 fault 是最後防線 |
| 開機時 Tailscale 位址晚到（F3） | `sp2-host.sh` 最長等 180 s，`exit 75` 由 launchd 重試，不再每 10 s 噴 traceback |
| launchd 的 log fd 沒有 `O_APPEND`，截斷後產生稀疏檔 | P4.2d 驗證閘；退路＝只在重啟時輪替 |
| exFAT mtime 造成備份重複複製 | 第二次 dry run 必須 0 檔；退路 `--size-only`＋sha 清單 |
| tape/0 有 F1c 以外的變體 | `read` 容忍；P4.4 驗收讀完 163 份數例外；G-F1 動工前重算 |
| `command()` 保留最後樣本改變雜湊 | felix 上沒有已存 `cmd_sha1`（F1b）；commit message 載明；`test_legs_pure.py` 為關係式斷言 |
| 兩個行程同寫 `runs/index.json` | P4.3a 的 per-pid 暫存名＋測試 |
| `realrecord` 重 import 延後使首次 `make()` 變慢 | 在 certify worker（`host/safety/certify.py:122-124`），不在 tick 上 |
| legs 曲柄角繪製可能畫錯 | G-E1 數值閘；通過前頁面標「unverified」 |
| `provenance.commit()` 整串與純 sha 混淆造成「部署沒生效」誤判 | `/api/deploy.sha` 專供比對（D1）；`test_sha_parsed_from_describe` |
| 工作樹 dirty 使 `git` 字串帶 `-dirty`、輪詢逾時 | 部署步驟 3 先要求 `git status --porcelain` 為空，否則 exit 7 |
| `tests/test_lane_place.py` 沙盒缺 `endpoints.json` | `Box` 複製該檔（D3）；`felix-lib.sh` 找不到時明確失敗 |
| felix 的 `/private/tmp/sp2-run-3ba6e417…` 其實是活的 | `felix-gc.sh` 自己跳過 `busy:`；先 `-n` |
| 誤刪不可取代的資料 | P4.4 只複製；felix 刪除需 U9＋冷藏碟 sha 核對 |

**每步回退總則**：repo 變更都是單一 commit，`git revert` 後即回到上一步（舊格式 reader、舊路徑預設值、舊 shim 都向下相容）；felix 變更的回退指令各步已列（`deploy-felix.sh sim <prev>`、`install.sh --uninstall`、`rm -rf ~/sp2-state/…/legacy`）；任何 felix 刪除沒有回退，所以放在最後並要求明確同意。

## 15. 需要使用者在場的實機步驟

| 閘 | 時機 | 使用者做什麼 |
|---|---|---|
| H-P4-1 | 第一次 `install.sh real`（屬 P1.10 的一部分） | 在機器旁確認驅動器關閉；`deploygate real` 必須回 `ok` 或 `no_owner` |
| H-P4-2 | 任何 `deploy-felix.sh real …` | 閘回 `ok` 時不需要；`--force-human` 只有使用者本人帶理由輸入，agent 永遠不傳（U3） |
| H-P4-3 | P4.4 遷移 | 只在 P1.10 之後（舊 daemon 已停、來源檔靜止）；不涉序列埠 |
| H-P4-4 | P4.5 felix 刪除 | 在聊天中明確回「可以」（U9），且冷藏碟 sha 已核對 |
| H-P4-5 | P4.3e 的 legs 繪製 | 人眼確認回放頁的腿動作合理（規則 4），並看 G-E1 數值 |
| H-P4-6 | P4.2c 步驟 5 的 `bootout com.stewart2.twin` | 停機 ≤ 30 s，不涉機器；使用者知會即可 |

P4 的任何步驟都**不**啟用驅動器、**不**開序列埠、**不**燒韌體；實機相關的唯一接觸點是 P1.10 的擁有者切換，由使用者在場執行。
