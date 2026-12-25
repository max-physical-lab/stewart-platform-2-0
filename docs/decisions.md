# 決策紀錄（ADR）

格式：Nygard 輕量版（標題、日期、狀態、脈絡、決定、後果）。每條的理由只寫有出處的內容；找不到理由就寫「理由未記錄」，不補推測。出處以 commit 短 hash、文件路徑或 `CLAUDE.md` 條目標示。新決策加在最後，編號不重用；推翻時新增一條並把舊條改成「已取代」。

## ADR-0001 主機做 IK、規劃與安全；G474 只跟隨曲柄角

- **日期**：2026-10-17（[`hardware/controller-g474.md`](hardware/controller-g474.md) §5「2026-10-17 定案」）
- **狀態**：已接受
- **脈絡**：未記錄；G474 的排程與 CAN 預算見 [`hardware/controller-g474.md`](hardware/controller-g474.md) §5。
- **決定**：IK、設定點濾波、規劃與安全檢查都在主機（`host/`）；G474 只把曲柄角轉成 F5 指令並讀編碼器。理由未記錄；文件只記定案日期。
- **後果**：G474 核心必須能在收不到主機時自行停下（斷線時停、保持，不 release，見 [`architecture.md`](architecture.md)〈連線監督與安全停機〉）；主機斷線即是機器的斷線。

## ADR-0002 一個行程擁有機器；頁面與腳本都是 `/ws` 客戶端

- **日期**：2026-11-30（commit `0475e611`，移除 agent 的 Arm 機制時的使用者決定）
- **狀態**：已接受
- **脈絡**：未記錄；一次只能有一個駕駛者由租約決定（見下）。
- **決定**：`host.server` 是唯一控制器；頁面、腳本、agent 都經它的 `/ws` 送命令、看同一份 frame。駕駛權由租約（`hwc.serve.lease`）決定，一次只有一個持有者。
- **理由**：`0475e611` 的說明：「an agent drives the real machine under the lease like any page; the user is told aloud before it moves」，即 agent 與人同樣受租約約束，不另開通道。
- **後果**：不存在旁路；模擬與研究在行程內組同一台機器（`host/session/siminproc.py`）。

## ADR-0003 模擬機跑實機同一份 C 韌體，不用 Python 鏡像

- **日期**：2026-10-27 起（`ea09f10b` 把 G474 交付核心 C 化並與 Python 模型逐位元比對）；2026-12-01 文件統一（`2dcfd83c`）
- **狀態**：已接受
- **脈絡**：早期的模擬用 Python 鏡像（已於 `3f31b2b5` 移除的 host/firmware.py）對照 C 移植（`ea09f10b` 的比對對象）。
- **決定**：模擬器（`host/emu/`）載入 `firmware/g474/core` 編出的 `libg474sim`，即 emu 機器的韌體就是實機的 C 核心。
- **理由**：`2dcfd83c`：「the simulated machine is the C firmware in every doc」，並移除 Python 的對應模組；`test_one_implementation` 的 TICK 與 READ_HZ 已不再有 Python 擁有者。`ea09f10b` 的說明是 C 移植與 Python 模型逐位元比對（parity）。
- **後果**：模擬器停住時的時間行為與實機不同（[`architecture.md`](architecture.md)〈主機端時間〉），韌體改動要重跑 C 測試與交付檢查。

## ADR-0004 頁面不跑 IK，只依主機給的關節向量畫 FK

- **日期**：理由與日期未記錄（`CLAUDE.md` 鐵律 6 已是現行規則）
- **狀態**：已接受
- **脈絡**：頁面若自己解 IK，會與主機的解分歧。
- **決定**：頁面只用主機給的 6×6 關節向量組 FK（`web/shared/kin/placement.js`）；控制頁的 ghost 頂板由姿態直接擺，不需 IK。
- **理由**：[`architecture.md`](architecture.md)〈頁面不跑 IK〉：「沒有 IK 的頁面不會與主機的解分歧。」
- **後果**：`tests/test_repo_rules.py` 與守衛測試擋頁面 IK；頁面要新的姿態資訊，一律問主機（`/api/place`）。

## ADR-0005 逆運動學用閉式解，沒有迭代

- **日期**：理由與日期未記錄
- **狀態**：已接受
- **脈絡**：未記錄。
- **決定**：`space/ik.py`（numba 核心）給閉式解；分支連續性由 `space/tracked_platform.py` 沿路徑追蹤。
- **理由**：未記錄。文件中可見的相關性質：「判定不依查詢歷史」（[`architecture.md`](architecture.md)〈定義〉）要求每次 IK 結果可重現，閉式解與分支追蹤符合這點。
- **後果**：分支要靠 `Platform.restore` 帶著「from」姿態走（[`architecture.md`](architecture.md)〈頁面不跑 IK〉）。

## ADR-0006 動作空間認證：指令姿態先認證才執行，網格牆是必要的

- **日期**：理由與日期未記錄（現行判定見 `space/`、`host/safety/guard.py`）
- **狀態**：已接受
- **脈絡**：只靠運動學關節表會放行連桿穿入馬達座（`architecture.md`〈為何需要網格牆〉）。
- **決定**：主機的每個指令姿態先由 `host/safety/guard.py` 在動作空間內認證，才執行；碰撞判定用精確網格（`space/`），FAST 牆只用下界判。
- **理由**：[`architecture.md`](architecture.md)〈為何需要網格牆〉：「只靠運動學表會放行連桿穿入馬達座 2.7 mm」。
- **後果**：判定依姿態本身而非查詢歷史，結果可重現（同一條）；產物過期時 `Plant` 拒用 build（web/assets/provenance.json）。

## ADR-0007 馬達選 MKS SERVO42D，不採用 42ES

- **日期**：2026-10-18（`995a26cc`、`ba202bd8`）
- **狀態**：已接受
- **脈絡**：兩款驅動板的選擇。
- **決定**：SERVO42D（單圈絕對編碼器）；模擬用 42D 的實測擬合模型。
- **理由**：使用者決定（`CLAUDE.md`「馬達已定」）。兩個 commit 只記錄決定與模型來源，沒有寫下選擇的理由。`docs/hardware/lessons-from-1.0.md` 只說 2.0 不採用多圈的 42ES，未說明原因：**理由未記錄**。
- **後果**：單圈編碼器只能在曲柄 ±11.25° 內唯一定位，開機定位需要降落位、歸零開關或曲柄端感測器（[`hardware/README.md`](hardware/README.md)〈已定〉，「開機定位」列）。

## ADR-0008 減速比 N = 16（1:16 兩級皮帶）

- **日期**：理由與日期未記錄（硬體清單列為「已定」）
- **狀態**：已接受
- **脈絡**：減速比決定馬達圈數與編碼器定位方式。
- **決定**：N = 16，由 `cad/full_gearbox.step` 定義。
- **理由**：未記錄。文件中的推論是：馬達 = 16 × 曲柄，任務盒內曲柄 ±34° 換算成馬達 ±1.5 圈（[`mechanics.md`](mechanics.md)「開機定位」條目）。這是後果，不是選擇此值的理由。
- **後果**：開機定位的硬約束（見 ADR-0007）；釋放時平台靠齒輪箱摩擦撐住，因此 Release 不設位姿守衛（ADR-0015）。

## ADR-0009 CAN 位址 = 腿號 + 1；兩條匯流排各三顆（腿 0–2 在 FDCAN2，腿 3–5 在 FDCAN1）

- **日期**：2026-10-17（ID 規則，`49009369`）；2026-11-24（三顆分配，`48cad1c4`）
- **狀態**：已接受（ID 與腿的對應在裝機時還要實測確認）
- **脈絡**：G474 有兩個 FDCAN 埠；每顆驅動器有固定 CAN ID。
- **決定**：ID = 腿號 + 1，全域唯一；核心 bus 0 = FDCAN2（腿 0–2），bus 1 = FDCAN1（腿 3–5）。
- **理由**：（a）同 ID 會撞回覆：驅動器的回覆帶的是請求的 CAN ID，核心必須在回覆可能到達時不對該驅動器送請求（`0e8a60b1`）。（b）每條匯流排的預算：F5 800 Hz 加讀取 100 Hz 在 500 kbps 約 47 %（`49009369`）。（c）`48cad1c4`：桌上實機是兩條匯流排各三顆，「user kept it」，所以分配跟著實機走。
- **後果**：`legmap` 在校正檔（`calibration.json`）記實際位址；5、6 互換的桌上實況見 [`hardware/README.md`](hardware/README.md)。

## ADR-0010 套件分層順序由 import-linter 強制（低層不 import 高層）

- **日期**：2026-12-01（`8365919a`）；2026-12-02（`8d9c4162`）
- **狀態**：已接受
- **脈絡**：實機主機曾從 `plant/` 讀驅動模型與 CAN，因此 import 它就會載入模擬套件。
- **決定**：`core`、`kin` → `twin` → `hw` → `space` → `plant` → `control` → `vision` → `host` → `ident` → `evals`；`hw/` 擁有實體機器的事實；`pyproject.toml` 的 `[tool.importlinter]` 在 `npm run lint` 中強制。
- **理由**：`8365919a`：「The real host read the drive model, the CAN bus and the servo fit from plant/, so importing them loaded the simulation package」，所以搬到 `hw/`。`8d9c4162`：把 contract 的順序定成真實的樓層（served > shadow > calrun : camera > session > cranklevel > cal : contract : rules : safety : tapes > emu : machine : sense : world > link > base），消除向上的 import 邊。
- **後果**：`calrun` 與 `camera` 互相 import，因此同一層（不能拆開）。

## ADR-0011 瀏覽器 viewer、FK 與服務骨架放在 hw-console（與 OpenMicroDuck 共用）

- **日期**：理由與日期未記錄
- **狀態**：已接受
- **脈絡**：three.js viewer、FK、ws 服務骨架在 Stewart 與 OpenMicroDuck 之間都要用。
- **決定**：這些共用模組在 `hw-console` repo（uv 套件 `hwc`，以 git rev 釘在 `pyproject.toml`）；本 repo 只留 Stewart 專屬部分。
- **理由**：`CLAUDE.md`〈身分〉：「Stewart 與 OpenMicroDuck 共用」。`main` 上不准 path source，升版走 `hw-console` 的 commit 再升 pin（[`workflow.md`](workflow.md)〈升 hwc 的 pin〉）。
- **後果**：改 viewer 或服務骨架要先在 `hw-console` 合併，再到本 repo 升 pin。

## ADR-0012 SIM 與 REAL 是兩個 hub、兩個狀態目錄；REAL 不得比 SIM 新

- **日期**：2026-12-01（`3845998b`）；REAL 不得領先 SIM 見 `deploy/deploy-felix.sh` 第 2 步
- **狀態**：已接受
- **脈絡**：SIM 驅動模擬器，REAL 接實機；兩者跑在同一台 felix。
- **決定**：SIM hub（埠 8730）與 REAL hub（埠 8731）只在 felix 跑；SIM 的狀態目錄是 `~/sp2-state/sim`，與 REAL 分開。部署時 REAL 只能與 SIM 同版或落後。
- **理由**：`3845998b`：SIM 與 REAL 共用 `SP2_STATE_DIR`，SIM 讀寫了實機的 `calibration.json`，「A trim or Follow on SIM was a write to the real machine's calibration」（12-01 發現）。`deploy-felix.sh` 第 2 步：「real may lag sim, never lead it」。
- **後果**：部署 REAL 前要先部署 SIM（見 [`entrypoints.md`](entrypoints.md)）。

## ADR-0013 推送閘以 LLM 審查為主，合併前只跑 lint 與 test:changed；完整測試在合併後由 felix 跑

- **日期**：2026-12-01（`tests.yml` 的說明：「user 12-01: merge first, keep cleaning up after」）
- **狀態**：已被 merge-queue 流程取代（2026-12-22，見 [`workflow.md`](workflow.md)〈推送閘〉）；合併前只有 `lint` 閘，`test:changed` 改為合併後檢查
- **脈絡**：推送閘與全套測試的分工（[`workflow.md`](workflow.md)〈推送閘〉）。
- **決定**：`CLAUDE.md` 規則 8：合併前只跑 `npm run lint` 與 `npm run test:changed`（距離 2 的測試檔）；合併後 `tests.yml` 在 GitHub hosted runner 跑預設層整套，每晚加 slow 層（#838；Mac 限定的檔每晚在 felix）。`npm test` 全套不在推送閘內。
- **理由**：`CLAUDE.md` 規則 8 寫「研究專案：LLM 審查為主」；`tests.yml` 的說明寫「user 12-01: merge first, keep cleaning up after」。
- **後果**：紅燈會在合併後才出現，修法是往前修（不回滾），見 [`workflow.md`](workflow.md)〈推送閘〉。

## ADR-0014 所有模擬判定由 Python 做，頁面只畫結果

- **日期**：理由與日期未記錄（`space/__init__.py` 與 `architecture.md` 現行）
- **狀態**：已接受
- **脈絡**：未記錄；文件只說明現行的分工。
- **決定**：Python 是唯一判定；頁面只畫主機回報的結果，不做碰撞或動作空間判定。
- **理由**：[`architecture.md`](architecture.md)〈動作空間的 Python 實作〉：「主機的安全閘、資產、`npm run reach`／`collide` 與設計研究都走這一份。Python 是唯一判定；頁面只畫結果。」
- **後果**：頁面的碰撞都要問主機（`/api/report`、`/api/joint`）。

## ADR-0015 Release 不設位姿守衛

- **日期**：2026-12-01（`architecture.md`〈Release〉記「使用者 12-01」）
- **狀態**：已接受（取代 1.0 的 5° 傾斜守衛）
- **脈絡**：1.0 沒有減速箱，手扶平台 release 會掉下去，因此 1.0 有傾斜守衛與強制 release 的規則。
- **決定**：2.0 不設位姿守衛；只有狀態與韌體的靜止規則（`moving`）會拒絕 Release（`host/safety/powerrules.py`）。
- **理由**：2.0 有 16:1 減速箱，任何機器到得了的姿態 release 後，平台會被摩擦力撐住或只下沉一點（[`architecture.md`](architecture.md)〈Release〉，使用者 12-01 的判斷）。
- **後果**：Release 的安全性依賴 ADR-0008 的減速比；換減速比要重新評估。

## ADR-0016 numba 核心的測試分類：有 libm 用每平台容差，無 libm 用一份共用 golden

- **日期**：2026-12-04（使用者要求評估把 `kfkernel`、`crankkernel`、`setpoint_kernel`、`camkernel` 降級為容差測試）
- **狀態**：已接受
- **脈絡**：這些核心是 numpy 的「編譯鏡像」（雙胞胎只活在測試裡）。Linux 上要容差，是因為**雙胞胎**用 OpenBLAS 的加總順序，不是核心不穩：`kfkernel`、`camkernel`、`setpoint_kernel` 只用 `+ - * / sqrt` 與 `fma`，按 IEEE 預期輸出每個平台逐位元相同：2026-12-04 實測 oscar M4 錄的 golden 在 felix M3 逐位元通過（`uv run pytest tests/test_kfkernel.py tests/test_camkernel.py tests/test_setpoint_kernel.py -k pinned`）；Linux 尚未實跑，由合併後的託管 CI 驗證，不通過就退回每平台 golden。容差是較弱的檢驗，還需要 `knife` 跳過與逐 tick 同態比較（`tests/test_setpoint_kernel.py`）。
- **決定**：(1) kf、cam、setpoint 的核心輸出各存一份 `tests/goldens/shared/`，每個平台比同一檔（`tests/kernel_inputs.py` 的平台無關輸入）；(2) 錄製只在 `mirrors_accelerate()` 的平台，且 numpy 雙胞胎在同批輸入逐位元通過；(3) kf 的 step 雙胞胎測試只在 Accelerate 斷言（逐位元），拿掉 step 測試的 Linux ulp 分支（`ball_accel` 與 `correct` 回放測試的容差留著）；cam 與 setpoint 既有的雙胞胎測試與容差分支**不動**（cam 的容差只是一個 `same()` 呼叫，無可刪；setpoint 是活的、與安全相關的，雙胞胎是獨立的第二版本）；(4) `crankkernel`、`control/ctlkernel.py`、`estimator.ball_accel` 含 libm 或被別處 import，**不在範圍**：`space/ikpose.py` import `crankkernel.rpy_matrix`、`ctlkernel` import `fma`／`rpy_matrix`，一個 ulp 就讓動作空間的 `SEARCH` pin 加到 14（`0cfda42f`）；它們維持每平台容差。
- **理由**：負向對照（暫時改，每次 `git checkout` 還原、不提交；`tests/kernel_inputs.py` 的 `*_run()` 與 golden 檔比對） `kfkernel._chain`、`camkernel._dot_s`、`setpoint_kernel._gemv` 的加總順序）時，共用 golden 單獨就變紅（沒有雙胞胎也是）；它逐位元，比 Linux 的 ≤ N ulp 容差嚴。使用者原案預估省 600–700 行不成立：核心（kf 57、cam 135、setpoint 225 行；連同不動的 crankkernel 207 行共 624）是正式實作，只換 oracle 刪得掉的是測試分支。這個決策買的是「測試更強且更簡單」，不是行數。
- **後果**：核心的加總順序仍受 Accelerate 約束（雙胞胎在 Mac 逐位元）；要拿掉 fma 鏈等算法簡化是另一個行為改動，需先量爆炸半徑（`space`、`ball_lag`、模擬數字 pin），未做。`setpoint_kernel` 的 `over > 1` 煞車判定在 1 ± ulp 處是擲硬幣（合成輸入 6000 tick 中 211 個 `|over − 1| < 1e-9`，製造方式見 `tests/kernel_inputs.py`；對真實軌跡的影響未量測），見 #331。`kfkernel` 後來換成另一個模型的濾波器，沒有 numpy 雙胞胎，(3) 對它不再適用：共用 golden 照舊，模型本身以數值差分、共變異數的定義與球的行為檢驗（`tests/test_kfkernel.py`、`tests/test_ballfilter.py`）。

## ADR-0017 Phase 2 實機階段凍結外圍工具與新 AST 守衛；雙機排程工具保留抽離藍圖

- **日期**：2026-12-06（使用者要求將工程預算集中到 Phase 2 實機與 `host/` 穩定度）
- **狀態**：已接受
- **脈絡**：本 repo 已有 16 項推送閘（`tools/lint.sh`：`ruff`、`tsc`、`baseline`、`lint-imports`、`depcruise`、`knip`、`eslint`、`lizard`、`ruff-format`、`vulture`、`strict_gate.py`、`strict_gate_js.py`、`complexity_gate.py`、`allowance_gate.py`、`suppression_gate.py`、`basedpyright`）與多個 ratchet 測試。外圍基礎設施（`tools/` 雙機排程、耗時預估、雲端批次與新的 AST 守衛）已足夠強，持續擴張只會提高自咬（meta-churn）比例，分散 Phase 2 實機驗證的工程預算。同時，原本針對 50 物理行的函式長度閘引發了橫向壓縮（200 字元行寬、單行多 `;` 語句），而 Python 的 `tools/complexity_gate.py` 實際上是依 AST 語句數（50 statements）計數、非物理行數。
- **決定**：
  1. **凍結外圍擴張**：Phase 2 實機期間，暫停為 `tools/`（排程／耗時預估／雲端）與 `web/control/` 新增非必要功能，亦不再新增 AST allow-list 守衛腳本；只做修 bug、縮減既有 ratchet 與實機直接需要的改動。
  2. **解除 Goodhart 橫向壓縮**：JS `eslint.config.mjs` 的 `max-lines-per-function` 放寬至 80 行（維持 `complexity: 15` 圈複雜度上限，並用 `npx eslint --prune-suppressions` 縮減既有的 `eslint-suppressions.json`；2026-12-16 進一步改為 `warn` 非阻斷）；等平行 `switch` 分支併入 `main` 後，再補啟單行多 `;` 語句限制（避免無謂的跨分支衝突）。Python `[tool.ruff]` 移除 `skip-magic-trailing-comma = true` 並將 `line-length` 由 200 降至 160，函式大小統一以 `tools/complexity_gate.py` 的 AST 語句數為準。2026-12-16 取消 zone 大小預算與 500 物理行硬上限（改為 `test_large_modules_warn_by_ast` 非阻斷警示），`line-length` 隨之調降至 120。
  3. **雙機排程與階段工具的未來抽離藍圖**：通用的本機／雙機排程與階段紀錄工具（`tools/lane*.sh`、`tools/felix-*.sh`、`tools/stages.py`、`tools/estimate*.py`、`tools/jobrec.py`、`tools/jobreg.py`）維持凍結；若日後有其他硬體專案需要共用，比照 [`hw-console`](https://github.com/max-physical-lab/hw-console)（ADR-0011）抽成獨立套件，透過 git pin 引入，不再與 Stewart 機器人本體耦合演進。
- **理由**：防線已完備，再加規則的邊際效益低於維護與誤報成本；解除物理行數壓縮可恢復正常可讀性而不降低圈複雜度與語句數防線。
- **後果**：`tools/` 排程／階段腳本在 Phase 2 僅做 bugfix；既有 ratchet（`tests/test_private_reach_ratchet.py`、`tests/test_getattr_ratchet.py`、`tools/complexity_baseline.json`、`firmware/g474/whitelizard.txt`，由 `tools/allowance_gate.py` 把關）持續只降不升。

## ADR-0018 Stewart 主機的即時執行器統一使用 Rust

見[退役範圍、維護分工與驗證指令](decisions/python-runner.md)。
