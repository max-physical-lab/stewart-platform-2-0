# Stewart Platform 2.0

六軸 Stewart 平台的**第二代**：機構重新設計（減速箱 + 萬向節式腿部關節），從零開發。
目前的階段：**由 CAD 建立可動的數位分身**。設計在 Shapr3D 裡完成，匯出 STEP 後，自動抽出零件、命名、上色，量出關節軸，再用 closed-form 逆運動學在瀏覽器中驅動整台平台。

> 這是**全新的 repo**，跟 1.0（`MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）沒有程式碼相依。1.0 留下的必要硬體知識已經搬到 [`docs/hardware/`](docs/hardware/README.md)。

![home pose](docs/process/22-cad-colors-and-finishes.jpg)

## 快速開始

```bash
uv sync                # Python 3.13 環境（build123d / OCP / numpy）
npm run build          # STEP → web/assets/{model.glb, catalog.json, rig.json, stewart.xml, meshes/}（約 30–40 秒）
npm test               # pytest（含整份 STEP 的整合測試）+ node --test（運動學）
npm run serve          # http://127.0.0.1:8710 唯讀 viewer
```

Viewer 是**純觀看**的：頁面上沒有任何互動元件，由 agent 透過 `window.twin.*` 或 URL（`?pose=0,0,20,5,0,0&view=-60,25,900&iso=legs/leg_0`）操作。API 見 [`docs/architecture.md`](docs/architecture.md#viewer唯讀由-agent-操作)。

## 現況

| 已完成 | 數值 / 說明 |
|---|---|
| STEP → 218 個零件（主體 212 + 相機 6），全部有階層名、CAD 色、表面處理 | `frame/`、`legs/leg_0..5/…`、`platform/`；規則不命中就 build 失敗 |
| 從幾何量出關節 | 每腿 6 軸（A 主動 + 5 被動），軸線交會誤差 < 0.01 mm；曲柄 68.80 mm、連桿 165.02 mm |
| closed-form IK + 分支追蹤 | 六腿閉合驗證：位置 1e-6 mm、旋轉 1e-5 rad；連續性測試 |
| MuJoCo 物理模型（`stewart.xml`） | 伺服跟 IK 曲柄角、關重力：平台誤差 ≤ 1e-9 mm；質量與致動器是佔位值，見 [`docs/simulation.md`](docs/simulation.md) |
| 過程影像紀錄 | [`docs/process/`](docs/process/README.md) |

| 未決（多數需要使用者決定，見 [`docs/hardware/README.md`](docs/hardware/README.md)） |
|---|
| 減速比、馬達型號（CAD 用的是 SERVO42D）、控制器、CAN 位址 ↔ 腿的對應 |
| 平台圓盤（r=110）在 CAD 中沒有接到頂座（r≈158） |
| 關節極限、碰撞、工作空間、Type-II 奇異面 |
| 上萬向節在 home 處 gimbal lock（見 [`docs/mechanism.md`](docs/mechanism.md#已知的機構特性)） |

## 文檔

- [`CLAUDE.md`](CLAUDE.md)：給 agent 的開發守則（`AGENTS.md` 是同一份）。
- [`docs/architecture.md`](docs/architecture.md)：pipeline、真相源、id 與命名、viewer API。
- [`docs/mechanism.md`](docs/mechanism.md)：拓撲、幾何、慣例、IK、已知特性。
- [`docs/simulation.md`](docs/simulation.md)：MuJoCo 模型、驗證數據、佔位值。
- [`docs/hardware/`](docs/hardware/README.md)：2.0 的硬體清單與待定項、1.0 實機教訓、SERVO42D/42ES CAN 手冊。
- [`docs/process/`](docs/process/README.md)：數位分身建構過程的截圖與結論。
