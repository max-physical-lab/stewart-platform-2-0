# Stewart Platform 2.0 — Agent 守則

> `AGENTS.md` → 本檔（symlink）。先讀這份，再讀 [`docs/architecture.md`](docs/architecture.md) 和 [`docs/mechanism.md`](docs/mechanism.md)。

## 身分：這是全新的 2.0

- 第二代 Stewart 平台，**機構重新設計、從零開發**。現階段的產出：用 Shapr3D 匯出的 STEP 建立可動的數位分身（Python CAD pipeline + three.js 唯讀 viewer + closed-form IK）。
- **跟 1.0 沒有程式碼相依**。1.0 = `~/project/stewart-platform`（GitHub `MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）。**預設不讀 1.0**：必要的硬體、協議知識、實機教訓都已經搬到 [`docs/hardware/`](docs/hardware/README.md)。只有在這裡查不到時才回 1.0 查，查到後把結論補進 2.0 文檔。
- **不要照搬 1.0 的程式或常數**。1.0 是 6-RSS 直驅、曲柄 73 mm；2.0 有減速箱、腿部是 R-U-S、曲柄 68.8 mm。所有幾何一律從 CAD 量。
- MANIFEST：`stewart-platform-2-0`，state=dev，managed_on=main（oscar），category=hardware。

## 鐵律

1. **Python 一律走 uv**（`uv run …`、`uv add …`），禁止直接用 `python`/`python3`。Node 用來跑 ESM 測試和靜態伺服。
2. **每個檔案 ≤ 300 行**。超過就拆模組，不要壓縮可讀性去湊行數。
3. **耗時的操作一律放背景**（build 約 30–40 s、pytest 整合測試約 25 s、任何超過 ~10 s 的指令）。
4. **結構要親眼看過，不准猜**：判斷零件是什麼、怎麼連接，必須在 viewer 裡用隔離或上色渲染確認。光看特徵數據推論的結論，要標明「未經目視確認」。
5. **過程影像全部保存**：每張有意義的截圖，依序編號複製到 `docs/process/NN-描述.jpg`，並在 `docs/process/README.md` 表格加一行（看到什麼、得出什麼）。截圖原檔在 session 的 tool-results 目錄（`mcp-Claude_Browser-blob-*.jpg`）。
6. **Viewer 保持唯讀**：使用者不需要任何 UI 互動，**不准加按鈕、滑桿、OrbitControls 或事件處理器**。所有操作由 agent 透過 `window.twin` 或 URL 參數完成。
7. **STEP 與生成物都不准手改**：`cad/simplified.step` 只能由使用者從 Shapr3D 重新匯出；`web/assets/` 是 build 產物（gitignored）。幾何數字只能從 `rig.json` 取得，JS 裡不准寫死。
8. **分階段 commit + review**：每個階段都要能獨立 commit，而且可編譯、可測試。commit 前 `npm test` 必須全綠；做下一階段的同時在背景派 agent review 上一階段。規範見 `phased` skill。
9. **數據說話**：結論要附上量測值或渲染圖；不確定就說不確定（例如減速比、CAN 位址）。

## 日常流程

```bash
npm run build     # 背景跑；規則不命中或幾何檢查沒過就直接失敗，不會寫出半套資產
npm test          # pytest + node --test
```

- **預覽**：`preview_start` → `twin`（`.claude/launch.json`，port 8710）。內建瀏覽器的截圖**常常落後一幀**：操作後等 ~1.5 s 再截；如果左下狀態列顯示的還是舊 pose，就再截一次。Viewer 沒有 rAF 迴圈，每次 API 呼叫完會自己 render。
- **辨識零件**：`twin.colorize('legs/leg_0', 0.15)` 給每個零件不同色並回傳 legend，搭配 `twin.view(az, el, dist, [x,y,z])` 對準關節近拍。
- **CAD 更新時**：使用者重新匯出到 `cad/simplified.step` → build。如果分類規則失敗（體積指紋或子組件名變了），先渲染確認新零件是什麼，再改 `twin/catalog.py` 的規則表，最後跑測試並截圖存檔。
- 相機（或其他配件）更新時：使用者連同一個主 CAD body（目前是 center_ring）重新匯出到 `cad/camera.step`；對位檢查不過就是座標系不同，請使用者重匯，不要在程式裡補偏移。
- 新增零件類型：在 `catalog.py` 加規則與命名 → 如果它屬於運動鏈，再決定它歸哪個剛體（`rig.py` 的 `BODIES` 依名稱前綴歸屬）→ 補測試。

## 已踩過的坑（別再踩）

- **GLTFLoader 會刪掉 node 名中的 `.` `[` `]` `:` `/` 和空白**。所以 part id 用 `-`/`#`；階層名不放進 GLB，只在 `catalog.json` 裡。
- **build123d 的 `import_step` 會丟掉 Shapr3D 的顏色**（Shapr3D 把顏色掛在每個 solid 的子形狀樣式上），而且會把名稱弄亂（`曲柄 (3)` 變成 `曲柄__3_`）。改用 `twin/step_parts.py` 直讀 OCAF。
- Shapr3D 匯出時，沒命名的 body 會叫 `COMPOUND`/`SOLID`，視同未命名；同名實例會帶 ` (n)` 後綴，比對時要去掉。
- **OCCT 的 `Quantity_Color` 是線性 RGB**，寫成 hex 前要轉 sRGB（`catalog._srgb`），three.js 的 `Color.set('#hex')` 會再轉回線性。
- 共用 TShape 的實例在 XCAF 裡共用 product label：GLB 的 id 必須掛在**實例**的 component label 上（`glb.py`）。網格要用 OCCT 原生的 `RWGltf_CafWriter` + `SetMergeFaces`（~10 s）；Python 逐頂點 tessellate 要好幾分鐘。
- **幾何不要先四捨五入再拿去算**。特徵與軸線一律保留 float，只在寫 JSON 時才取位數（曾經因此讓「交會 0.001 mm」淪為取整噪音）。
- **JSON 裡的點經過取整，彼此不再一致**：JS 端的 `rodLen`、`pivot` 要從關節點重新推導，不要直接讀檔案裡的值。
- 上萬向節在 home 處 gimbal lock，Rr、R3 會快速對轉，這是真實物理（見 `docs/mechanism.md`）。不要把它當 bug「修掉」。分支追蹤靠逐步二分細分。
- Three r160：切換 `material.transparent` 後必須設 `material.needsUpdate = true`，否則淡化不會生效。

## 待使用者決定（只有這類才問）

減速比、馬達型號（42D 或 42ES）、控制器選型、CAN 位址 ↔ 腿的對應與方向、平台圓盤與頂座在 CAD 中沒接上的缺口、相機板在 CAD 中沒有固定件（PCB 頂面距 center_ring 底 1.0 mm）、相機鏡頭 102° 是對角還是水平、相機板的安裝方向（決定 4:3 長邊朝哪個方向）、要不要調整 R3 的傾角以避開 gimbal lock。其餘技術選型、實作細節，自己依最佳實踐決定，事後簡報。

## 文檔地圖

| 檔案 | 內容 |
|---|---|
| [`README.md`](README.md) | 專案簡介、快速開始、現況 |
| [`docs/architecture.md`](docs/architecture.md) | pipeline、真相源、id/命名、viewer API |
| [`docs/mechanism.md`](docs/mechanism.md) | 關節拓撲、幾何、慣例（pose、腿序、軸向號）、IK、已知特性 |
| [`docs/simulation.md`](docs/simulation.md) | MuJoCo 模型：拓撲、慣例、驗證數據、**佔位值清單**（質量、致動器） |
| [`docs/hardware/README.md`](docs/hardware/README.md) | 2.0 硬體清單、待定項、手冊索引 |
| [`docs/hardware/camera.md`](docs/hardware/camera.md) | 相機規格、CAD 替身、壓克力折射造成的視野與誤差 |
| [`docs/hardware/lessons-from-1.0.md`](docs/hardware/lessons-from-1.0.md) | **碰硬體前必讀**：CAN 同 ID 相剋、vFOC 純 P、編碼器、傾倒、安全紀律 |
| [`docs/process/`](docs/process/README.md) | 建構過程截圖與結論 |
