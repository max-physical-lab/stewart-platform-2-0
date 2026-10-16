# Stewart Platform 2.0

六軸 Stewart 平台的**第二代**：機構重新設計（減速箱 + 萬向節式腿部關節），從零開發。
目前的階段：**由 CAD 建立可動的數位分身**。設計在 Shapr3D 裡完成，匯出 STEP 後，自動抽出零件、命名、上色，量出關節軸，再用 closed-form 逆運動學在瀏覽器中驅動整台平台。

> 這是**全新的 repo**，跟 1.0（`MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）沒有程式碼相依。1.0 留下的必要硬體知識已經搬到 [`docs/hardware/`](docs/hardware/README.md)。

![home pose](docs/process/22-cad-colors-and-finishes.jpg)

## 快速開始

```bash
uv sync                # Python 3.13 環境（build123d / OCP / numpy）
npm run build          # STEP → web/assets/{model.glb, catalog.json, rig.json}（約 20–30 秒）
npm test               # pytest（含整份 STEP 的整合測試）+ node --test（運動學）
npm run serve          # http://127.0.0.1:8710 唯讀 viewer
```

Viewer 是**純觀看**的：頁面上沒有任何互動元件，由 agent 透過 `window.twin.*` 或 URL（`?pose=0,0,20,5,0,0&view=-60,25,900&iso=legs/leg_0`）操作。API 見 [`docs/architecture.md`](docs/architecture.md#viewer唯讀由-agent-操作)。

## 現況

| 已完成 | 數值 / 說明 |
|---|---|
| STEP → 212 個零件，全部有階層名、CAD 色、表面處理 | `frame/`、`legs/leg_0..5/…`、`platform/`；規則不命中就 build 失敗 |
| 從幾何量出關節 | 每腿 6 軸（A 主動 + 5 被動），軸線交會誤差 < 0.01 mm；曲柄 68.80 mm、連桿 165.02 mm |
| closed-form IK + 分支追蹤 | 六腿閉合驗證：位置 1e-6 mm、旋轉 1e-5 rad；連續性測試 |
| 頂座鎖上頂板（螺栓孔約束） | 殘差 0 mm；R3 垂直 |
| 零件級碰撞偵測 + 關節極限 + 視覺檢查 | `twin.inspect(pose)`、`npm run collide`、`npm run limits` |
| 頂板重新設計（原設計同對腿在 home 互撞） | r=110 mm、β=29°、頂板 Ø259.4：整個任務空間無碰撞（間隙 ≥1.5 mm），以剛性最高者為準；STEP：`cad/out/moving_plate.step` |
| 過程影像紀錄 | [`docs/process/`](docs/process/README.md) |

| 未決（多數需要使用者決定，見 [`docs/hardware/README.md`](docs/hardware/README.md)） |
|---|
| 減速比、馬達型號（CAD 用的是 SERVO42D）、控制器、CAN 位址 ↔ 腿的對應 |
| 任務工作空間的大小（目前假設 ±25 mm、±15° 傾斜、±20° yaw） |
| 下一個瓶頸：下降＋傾斜時連桿撞到自己的馬達座（見 [`docs/mechanism.md`](docs/mechanism.md#約束全貌由-3d-模型直接求出)） |
| Type-II 奇異面的完整分布、減速箱背隙 |

## 文檔

- [`CLAUDE.md`](CLAUDE.md)：給 agent 的開發守則（`AGENTS.md` 是同一份）。
- [`docs/architecture.md`](docs/architecture.md)：pipeline、真相源、id 與命名、viewer API。
- [`docs/mechanism.md`](docs/mechanism.md)：拓撲、幾何、慣例、IK、已知特性。
- [`docs/hardware/`](docs/hardware/README.md)：2.0 的硬體清單與待定項、1.0 實機教訓、SERVO42D/42ES CAN 手冊。
- [`docs/process/`](docs/process/README.md)：數位分身建構過程的截圖與結論。
