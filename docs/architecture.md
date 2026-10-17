# 架構：CAD → 數位分身

```
cad/simplified.step ──(Shapr3D 匯出, AP242)   cad/camera.step（配件，見下）
   │  twin/step_parts.py   OCAF 直讀：212 個帶位置的 solid、原始 Unicode 名、每個 solid 的 CAD 色
   │  twin/model.py        主 STEP + 配件 STEP（參考體對位檢查）= 218 個 solid
   │  twin/features.py     圓柱面 → 共軸群組（軸承座 / 軸 / 孔）= 關節的證據
   │  twin/catalog.py      分類 + 命名（階層名）+ 色彩/表面處理；腿的分派、A 軸方向
   │  twin/rig.py          每腿 6 個關節軸、lower/upper 中心、曲柄長/連桿長；剛體歸屬
   │  twin/camera.py       相機針孔位姿 + 規格 FOV + 經壓克力折射的視野（rig.json `camera`）
   │  twin/glb.py          OCCT BRepMesh + RWGltf_CafWriter → 一個 GLB，一個 node 對一個 part id
   │  twin/home.py         每腿 home 關節角（web/kin home 分支的移植，測試釘住兩邊相等）
   │  twin/mass.py         OCCT 體積積分 × 材料密度 → 質量/質心/慣量（佔位值見 simulation.md）
   │  twin/mjcf.py         MuJoCo 模型：RUS + connect、home 佈局、STL 網格、eye 相機（docs/simulation.md）
   ▼  twin/build.py        全部算完才寫檔（失敗不會留下 id 不一致的資產）；MJCF 先在暫存目錄編譯並驗閉合
web/assets/{model.glb, catalog.json, rig.json, stewart.xml, meshes/}   ← 生成物，gitignored，`npm run build`
   │
   ▼  web/（three.js r160，importmap 走 CDN，沒有 bundler）
   main.js     入口：載入三份資產，暴露 window.twin
   viewer.js   場景、燈光、Z-up 相機、render-on-demand（沒有 rAF 迴圈）
   parts.js    catalog 名稱 → THREE.Group 樹；每個 mesh 一個材質；用 glob 定址
   rig.js      kin 解出的剛體變換 → mesh.matrix（世界座標，群組保持 identity）
   kin/        math.js（無依賴）/ leg.js（6R POE + closed-form IK）/ platform.js（分支追蹤）
```

## 真相源（SoT）

| 東西 | 唯一真相源 | 注意 |
|---|---|---|
| 幾何、配置、顏色 | `cad/simplified.step`（Shapr3D 原檔在使用者的 Shapr3D） | 只能重新匯出，**不要手改** STEP |
| 配件 STEP | `twin/model.py` 的 `ACCESSORIES`（id 命名空間 → 檔案） | 從同一份 Shapr3D 設計另外匯出；必須連同至少一個主 CAD 的 body 一起匯出（名稱＋體積＋bbox 對得上 = 同座標系），參考體與 < 0.01 mm³ 的碎片在載入時丟掉 |
| 零件分類規則 | `twin/catalog.py` 的 `ARM_RULES` / `SUPPORT_RULES` / `MOTOR_PARTS` / `CAMERA_RULES` | 依「Shapr3D 子組件名 + 體積指紋（±1%）」比對；每個 solid 必須恰好命中一條規則，否則 build 直接失敗 |
| 關節軸與 RUS 幾何 | `twin/rig.py`（從 CAD 量測） | 不要在 JS 裡手寫任何幾何常數 |
| 運動學 | `web/kin/` | 純 JS ES module，node 與瀏覽器共用 |
| 物理模型 | `twin/mjcf.py`（拓撲、伺服、阻尼）、`twin/mass.py`（密度表） | `stewart.xml` 是生成物；`tests/test_mjcf.py` 用 web/kin（node，`tests/ik_poses.mjs`）驗證 |
| 表面處理預設 | `twin/catalog.py` 的 `FINISHES` | 顏色一律來自 CAD |

## Part id 與名稱

- **id**（`0-0-5-1-1#2`）= 組件樹的子索引路徑 + leaf 內的 solid 索引。在同一份 STEP 結構下是穩定的；它是 GLB node 名，也是所有資產之間的鍵。用 `-`/`#` 是因為 GLTFLoader 會刪掉 `.` `[` `]` `:` `/` 和空白。
- **name**（`legs/leg_0/rod/end_plate_a`）= 給人和 agent 用的階層名，由 catalog 生成。成對零件用 `_a`/`_b`（沿 A 軸由內而外），頂座用 `plate_lower`/`plate_upper`；同類多個的用 `_0.._n`。
- 配件的 id 帶命名空間前綴（`cam-0-0#27`），不會撞到主 STEP。
- 組織：`frame/…`、`frame/camera/…`、`legs/leg_i/drive/{motor/…, motor_block, gearbox}`、`legs/leg_i/{crank, crank_yoke, rod, rod_yoke, fork, mount}/…`、`platform/top_disk`。腿底下的群組 = 運動學剛體；`drive/` 裡只有 gearbox 會跟著曲柄轉（輸出端）。

## Viewer（唯讀，由 agent 操作）

使用者要求：**畫面純觀看，沒有任何 UI 互動**；所有操作由 agent 透過 `window.twin` 或 URL 參數完成。

- URL：`?pose=x,y,z,r,p,y&view=az,el,dist&iso=<pattern>&eye`
- `twin.eye()`：從相機看出去（`rig.camera`，針孔、4:3 letterbox，不畫折射）；`twin.view()` 回到一般視角。
- `twin.setPose([x,y,z,roll,pitch,yaw])` → `{ok, crankDeg[6], failed[]}`。失敗時保持原狀。
- `twin.view(az, el, dist, [tx,ty,tz])`：相機（az 從 +X 往 +Y 量，單位度；dist 單位 mm）。
- 零件（pattern 是 glob：`*` 不跨 `/`、`**` 跨層；pattern 會連同整棵子樹一起比對，所以 `legs/leg_0/rod` 就等於整個 rod 剛體。例如 `legs/*/fork`、`**/screw_*`）：`find`、`isolate(pattern, ghost)`、`colorize(pattern, ghost)`（回傳 legend）、`style(pattern, {color, opacity, visible, finish})`、`reset()`、`tree()`。
- 也暴露 `catalog`、`rig`、`kin`、`scene`、`camera`。API 以 `web/parts.js` 與 `web/main.js` 的檔頭註解為準。

## 生成物與工具

- `npm run build`（= `uv run python -m twin.build`）：約 30–40 s，**一律放背景跑**。
- `npm test`：pytest（含載入整份 STEP 的整合測試，約 25 s；MJCF 測試需要先 build）+ `node --test tests/*.test.mjs`（kin 測試需要先 build 出 `rig.json`）。
- 預覽：`.claude/launch.json` 的 `twin`（port 8710，靜態伺服 `web/`）；手動跑則用 `npm run serve`。
