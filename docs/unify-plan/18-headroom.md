# 18 Headroom：每個姿態的操作誤差餘量（X63／M8 的速度上限來源）

狀態：**設計，未實作**。分支 `x63-headroom-design`，從 origin/main `36962e16` 切，只加本檔。不改 `space/`、`host/`、閉包（159 檔）。
依據：`16-motion-control.md` §6–7（M8，motion-m2a `0ae20ea2`）、`17-limits.md`、`14-deviations.md` X53／X59、`space/` 現行程式。
所有數字標明來源；沒量過的標「估計」。

## 0. 結論

1. **運動學半邊可以是認證的副產物**，不需要第二次 IK 掃描：`space/error.py` `slack()` 已在 27 個球狀態解過 IK，斜率與曲率（`nbfall.curves`）就是餘量的係數。
2. **網格半邊不是免費的**。`space/probe.py` 為了早退，只算到「過 base」為止；`space/drift.py` 的 pad 界最鬆。要匯出連續餘量，必須對認證通過的樣本把 pair 界收緊到 least（樹走訪）。成本未知，需要 pilot 量測。
3. **不需要 SEARCH bump**。餘量匯出做成「對已認證樣本的後處理」，不改搜尋的任何判定，因此不改 `motion_space.json` 的內容與簽章；寫入獨立檔 `motion_headroom.npz`（見 §5）。只有當搜尋本身要改（例如拿掉早退）時才 bump `SEARCH`（`space/space.py:SEARCH`，CLAUDE 規則）。
4. 介面：`vmax(s) = min(K8_CEIL, V_MODEL_MAX, M8⁻¹(h(pose(s)), pose(s), A))`，`M8⁻¹` 是 v 的單調二分（§4）。
5. 下界的證明義務有三條（§3）；第三條（插值的 Lipschitz 常數）目前只能靠量測加安全係數，**不是證明**，須誠實標註。

## 1. 現況（事實）

| 項目 | 現況 | 來源 |
|---|---|---|
| 操作誤差 | `ERR = {e: 1.5 mm, rho: 150}`；度量 `|Δc| + ρ·|Δθ|` | `space/error.py:ERR`，`ikpose`／`drift` 同度量 |
| 證書判定 | 布林。`CLEAR = 1.5 mm`（pair 在 margin 下淨空） | `space/collide.py:46` |
| 運動學球 | `slack(P, err)` 在 27 個球狀態（12 極點＋15 兩軸混合）解 IK，回 `dq`、`ratio`、`rigid`、`ball`；失敗回 `stop`（reach／branch／singular／condition） | `space/error.py`、`space/nbfall.py` |
| 網格球 | pair 距離下界：`pad`（球）、`pieces`（三角球群）、`slab`（hull 間隙）、`least`（樹走訪，最緊） | `space/drift.py` 檔頭 |
| 探針 | 判定只對 `base`（或 `need`）；`nbprobe._slab` 內部算出數值 `gap`，但對外只回傳判定；通過即停（cheapest certificate），不會為每個 pair 算最緊的界 | `space/probe.py` `_mesh`、`space/nbprobe.py` `_slab` |
| 2D 間隙表 | 四分樹的 CLEAR／SHORT 葉，只對 base 判定 | `space/clearance.py` |
| 閉包 | `space/limits.py` 是 `tools/closure-guard.py` 的 ROOT；`space/` 的改動須先查閉包 | `tools/closure-guard.py:19` |
| M8 | `e_off ≈ k·box(J(θ_mid), c_v·v + c_A·A)`，`k = 0.718`（60–250 deg/s 擬合）；`c_v = 0.00450`，`c_A = 0.00401`；僅 v ≤ 250 有資料 | `16` §6.6；`m8/m8_off.py`（motion-m2a） |
| 物理上限 | `K8_RPM = 1500`（bench，供電 12–14 V）；`RPM_MAX = 2500`（rpm_cap）；齒比 N = 16 → 曲柄 **562.5** 與 **937.5 deg/s** | `balance/servo.py:33–39`、`:115` |
| 搜尋規模 | 整套 assets ~60 min（6 workers）；felix run 槽 ncpu/4 = 2 workers，約 3 倍 | `docs/workflow.md` 第 9、13 行 |

## 2. ① 匯出什麼、怎麼存

### 2.1 定義

對認證的姿態 P，`h(P) := sup{ e ≥ 0 : 對每個 e' ≤ e，球 B(P, e') 的所有狀態都可行（運動學＋網格，CLEAR）}`。
因為可行性對 e 單調（球是巢狀的），認證集合對 e 是向下封閉的，所以 `h(P)` 是唯一的分界點。
`h(P) = ERR.e × λ*`，λ* 是「半徑為 λ·ERR 的球剛好第一次失敗」的縮放因子。

M8 用的是「局部 θ-線性路徑」版本。本設計的 h 用整球，比它保守（球包含路徑的所有方向）。路徑局部版本是之後的收緊，不在本檔範圍。

### 2.2 運動學餘量（零額外 IK）

對每個約束 k（6 條腿的關節擺幅 `dq`、各 body 的 ratio、reach 殘差、σ_min 的 condition）令 `m_k` 為它在 P 的餘裕（距離限制的值），`F_k(λ)` 為它在球半徑 λ·ERR 上的最大變化。

由 `nbfall` 的二階模型：`F_k(λ) ≤ λ·a_k + λ²·b_k + R_k(λ)`，其中 `a_k`、`b_k` 取自 `curves()` 在 ERR 的斜率與曲率份額，`R_k` 是高階項，用來源的 ratio 幾何級數界住（`nbfall.rest`，`FORM = (4.2, 7.2)`）。`R_k` 對 λ 單調不減。

於是 `λ_k* = max{λ : m_k − (λ a_k + λ² b_k + R_k(λ)) ≥ 0}`，用二分（單調）求得，或在忽略 R 的二次式上閉式求解後取保守界。ratio 在 λ 下近似線性：`ratio(λ) ≈ λ·ratio(ERR)`，所以奇異上限 `λ_sing = 1 / ratio(ERR)`（ratio ≥ 1 即奇異）。

運動學餘量：`h_kin(P) = ERR.e × min_k min(λ_k*, λ_sing)`。

### 2.3 網格餘量

對每個認證的 pair j，`drift` 的 least 界在 ERR 給出下界 `g_j(ERR) ≥ 距離下界`，其 λ 相依性與運動學同形：`g_j(λ) = g_j(ERR) − (λ a_j + λ² b_j + R_j(λ))`（每個頂點、每片三角、每條腿各自的下降，取最小，沿用 `pitfalls.md#error-ball` 的規則）。

`λ_j* = max{λ : g_j(λ) ≥ CLEAR}`，`h_mesh(P) = ERR.e × min_j λ_j*`。

總餘量：`h(P) = min(h_kin(P), h_mesh(P))`，並記下綁住它的約束（binder）。

### 2.4 表示：沿認證路徑的樣本，不是 6 維格點

認證只對 `space_tasks.json` 的路徑樣本成立（`pipeline.py` 寫出的 `tasks[].path`）。規劃器的姿態通常不在樣本上，所以要插值。每個樣本 i 存：

| 欄位 | 內容 | 位元組（量化後） |
|---|---|---|
| `G_i` | 綁住約束的餘量 `m − CLEAR`（mm，ERR 尺度） | 4（float32，0.001 mm） |
| `a_i`、`b_i` | 綁住約束的一、二階係數 | 8 |
| `L_i` | 餘量對姿態的 Lipschitz 界（mm 餘量 / 度量 mm） | 4 |
| `κ_i` | 係數 a、b 對姿態的 Lipschitz 界 | 4 |
| `binder` | 綁住約束的代碼（關節／pair 索引） | 2 |

每樣本約 22 B。插值（任意姿態 P，離最近樣本 i 的度量距離 d_i）：

`h(P) ≥ max_{i: d_i ≤ D} λ(G_i − L_i·d_i, a_i + κ_i·d_i, b_i + κ_i·d_i)`，λ(·) 是上述二次式的根。
`D` 是插值的有效半徑。D 之外（沒有樣本）`h := 0`，規劃器必須拒絕（不在認證集合內）。

## 3. ② 證明義務

下界要成立，必須滿足以下三條；每條列出現在的依據與缺口。

**(a) 點上的下界。** 對認證樣本 P，任何 e' < h(P)，球 B(P, e') 的每個點都可行。
- 依據：`nbfall` 的二階模型與 `drift` 的 least 界，在 ERR 已用於認證。
- 缺口：現行證明是針對半徑 ERR。要對 λ·ERR 成立，需要同一論證對任意半徑成立。論證在 λ 上是尺度不變的（球是 W 的線性縮放，`nbfall.W`），但需要測試驗證（T1）。

**(b) 單調性。** `F_k(λ)`、`g_j(λ)` 對 λ 單調，所以可行集合 `{λ : 可行}` 是 [0, λ*) 的區間，`h` 為根。
- 依據：`a, b, R ≥ 0`（斜率與曲率的絕對值界；`nbfall.FLOOR` 處理捨入）。
- 缺口：`R` 的 λ 單調性來自幾何級數的形式，需在 `nbfall.rest` 的程式碼上確認（T2）。

**(c) 插值的 Lipschitz 界。** `G`、`a`、`b` 對姿態的變化被 `L_i`、`κ_i` 界住。
- 依據：`pitfalls.md#error-ball` 的「一階界不夠，要二階與來源比率」。`L`、`κ` 的上界來自相鄰樣本的 Jacobian 與曲率份額。
- **缺口（誠實標註）**：目前 `L`、`κ` 只能用相鄰樣本的有限差分估計，再乘安全係數 2。這不是證明。在證明完成前，`h` 應標示為「量測後加安全係數」，並在 SD-motion 的 Rule 中以此為界。

**測試（實作時必須有）**
- T1（點上下界）：隨機抽 200 個認證樣本，取 `e' = 0.999·h`，用 `space/oracle.py` 的 `Oracle.at` 在球樣本上檢查，必須無失敗。
- T2（單調）：同一樣本上，e' 增加時失敗點只能增加，不能消失。
- T3（插值）：樣本對的中點上，插值的 h 不得超過 `Oracle.at` 二分求得的真值（容差 0.001 mm）。
- T4（奇異）：ratio ≥ 1 的樣本，`h_kin` 必須等於 `λ_sing·ERR`，不能超過。

## 4. ③ 規劃器介面

```
headroom(doc, pose) -> (h_mm, binder)        # 插值的下界；(0, None) 在認證集合外
M8_inv(h, pose, A) -> v_max (deg/s)          # max v：k·box(J(pose), c_v·v + c_A·A) ≤ h；v 的二分（單調）
vmax_s(s) = min(K8_CEIL, V_MODEL_MAX, M8_inv(headroom(doc, pose(s))[0], pose(s), A(s)))
```

- `box(J, r)`：64 個符號組合的最壞角（`m8/m8_off.py` 的定義），對 r 單調，所以 `M8_inv` 是單一根。
- `A(s)`：每條腿的行程。M8 用整段移動的行程（保守）；規劃器取剩餘行程。
- `K8_CEIL = 562.5 deg/s`：K8（1500 RPM bench）÷ N·360/60 的換算。這是唯一已量測的上限；937.5 deg/s（2500 RPM）需要 L5（24 V、負載下）確認供電比例才能採用。
- `V_MODEL_MAX = 250 deg/s`：M8 的擬合範圍。不外推（M8 §6.7）。
- 輸出：`vmax(s)` 的分段值，與綁住者代碼（`kin:<約束>`、`mesh:<pair>`、`K8`、`M8`、`V_MODEL`）。報告時逐段列出綁住者。
- 與 M3 的關係：M3 的 `vmax` 是常數；這裡把它換成 `vmax(s)`。`plan_move`／`plan_path` 的時間律仍是 min-jerk（M6 的決定），`vmax(s)` 只作為每段速度的上限（`budget` 的 `w_max = min(物理, vmax(s))`）。

## 5. ④ 成本與檔案

**運動學餘量**：每個認證樣本，對約 10 個約束做二次式求根，約 O(µs)（估計，未量測）。

**網格餘量**：成本主要在 least 界。
- 每個認證樣本 × 需要收緊的 pair × t_least。
- 現行 coal 距離查詢每姿態 0.3–6 s（`pitfalls.md`），但 drift 的 least 是編譯版樹走訪，每 pair 約 ms（估計，未量測）。
- **pilot 必須量**：(i) 認證樣本數、(ii) 每樣本需收緊的 pair 數、(iii) 每 pair 的 t_least。在 felix 上對 2000 個樣本跑一次（run 槽 4 GB，8 slots，stamp 之後）。

**建置時間**：後處理只讀 `space_tasks.json` 的路徑樣本，不動搜尋。若 pilot 顯示總時間 ≤ 20 % 的 `npm run space`（約 60 min × 0.2 = 12 min，6 workers），就採用；否則只對 D 網格上的稀疏樣本算（代價是插值半徑 D 變大，v_max 變保守）。

**檔案大小**：
- 樣本 N，每樣本 22 B：N = 10⁵ → 2.2 MB；N = 10⁶ → 22 MB。
- 寫入獨立的 `web/assets/motion_headroom.npz`（或 `design/out/`，若不進 assets），與 `motion_space.json` 分開，所以不改 `motion_space.json` 的簽章。
- 簽章：`space_signature(...)` ＋ 常數 `HEADROOM_VERSION`，不一致就拒讀（與 `space/space.py` 同規則）。

**SEARCH**：不 bump。理由：後處理不改任何判定，認證集合不變。若 pilot 發現必須拿掉早退（例如 pad 界無法給出可用的數字）才會改搜尋，那時才 bump `SEARCH: 13 → 14`，並重建整套 assets（~60 min 6 workers，felix 2 workers 約 3 倍）。

## 6. ⑤ 進 SD-motion stamp day 的內容

全部在最終的樹上建 assets（X53 規則）。依賴與順序：

1. **餘量後處理**（`space/` 新模組＋`motion_headroom.npz`）。`space/limits.py` 是閉包 ROOT，新模組若被它 import 就進閉包，先跑 `tools/closure-guard.py`。pilot 在 stamp 之前量完。
2. **M3 `vmax(s)`**：`host/plan.py` 在閉包內，只能 stamp day 改。`vmax` 從常數改成 `vmax(s)` 函式。
3. **X59 常數抽出**：`TORQUE_SHARE = 0.8`（`host/plan.py:45`）與 `RPM_MAX`、`K8_RPM`、供電比例（`balance/servo.py`）抽成單一共用模組，`trajectory_report` 與 `K8_CEIL` 都 import 它。X59 的 `trajectory_report` 副本在 stamp 後刪除。
4. **SINK_MM = 2.0**（`17-limits.md` 第 32 列，`balance/through.py:22`）：**缺資料**。需要 contacts 掃描的穿入深度（stamp 的 j26 探針輸出）才能導出。本設計不產生它；列為 stamp 的輸入。
5. **K8 的 L5 確認**：不擋 stamp，但決定 `K8_CEIL` 用 562.5 還是 937.5。在 L5 之前用 562.5。

## 7. 未解與限制

- **M8 的數字對不上**（`16` §6.6）：Master 的 `wc-frac.json` 比 Lane E 的重算高約 1.5 倍。本設計的 `h` 與 `M8_inv` 與此無關（不依賴 M8 的係數值），但 `vmax(s)` 的實際數字要等 M8 對齊後才能採信。
- **M8 只到 250 deg/s**：`V_MODEL_MAX` 是硬上限，不外推。
- **`errslack.py` 找不到**：`16` §6.6 引用的 `~/tmp/sp2/errslack.py` 不在 felix 的 `~/tmp/sp2/`（那裡只有 `edge.py`）；M8 的定義以 `docs/unify-plan/m8/m8_off.py`（motion-m2a）為準。
- **插值常數 `L`、`κ`**：§3(c)，目前只是量測加安全係數。
- **路徑局部餘量**（θ-線性版本）未設計，是之後的收緊。
