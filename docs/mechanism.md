# 機構與運動學

所有數值都由 `twin/rig.py` 從 `cad/simplified.step` 抽出（`web/assets/rig.json`）。CAD 改了就重新 build，**不要在這裡手改數字**；本頁只記錄結構、慣例，以及 2026-10-17 那版 CAD 的量測值，方便對照。

## 拓撲：6 × R-U-S（等效 RUS）

每條腿是 6 個轉動關節串成的鏈（結構已用逐 solid 隔離渲染確認過，圖見 `docs/process/03–07`）：

```
frame ─A(馬達,主動)→ crank ─Rc→ crank_yoke ─R1→ rod ─Rr→ rod_yoke ─R2→ fork ─R3→ mount ═(3×M3)═ moving_plate
                         └── 下萬向節 (Rc⊥R1，交於 lower) ──┘   └──── 上萬向節 (Rr,R2,R3 交於 upper) ────┘
```

| 關節 | 位置 | 實體 |
|---|---|---|
| A | 馬達 → 減速箱 → hub，同軸 | 主動（兩級 GT2 皮帶，N = 16，[`mechanics.md`](mechanics.md) §1） |
| Rc | 曲柄的 6 mm 軸 ↔ 夾具的軸承 | 被動；繞曲柄臂自轉 |
| R1 | 夾具叉口的軸承 ↔ 連桿端板的舌片銷 | 被動；跟 A 平行（相差 0.46°） |
| Rr | 連桿 ↔ 上夾具的軸承 | 被動；連桿自轉 |
| R2 | 上夾具眼孔的軸承 ↔ 叉的銷 | 被動 |
| R3 | 叉軸 ↔ 頂座的軸承 | 被動 |

- 下關節 Rc+R1 = 萬向節（2 DOF），中心是 `lower`；上關節 Rr+R2+R3 = 球關節（3 DOF），中心是 `upper`。所以每腿 = R + U + S（6 DOF）。
- 運動學等效為經典旋轉式 RUS：決定曲柄角的只有 `pivot`、`lower`、`upper` 三個點加兩個長度。
- 實測：抽出的軸線都通過共同中心，**誤差 < 0.01 mm**（這是 build 時強制的閘門）。之後把各軸理想化成恰好穿過中心。

## 幾何（2026-10-17 CAD）

| 量 | 值 |
|---|---|
| 曲柄長 `crank_len`（pivot→lower） | 68.80 mm（六腿一致到 0.001 mm） |
| 連桿長 `rod_len`（lower→upper） | 165.02 mm |
| pivot | 半徑 163.2 mm（CAD 158.2 + 曲柄延伸 e=5），z=20；方位角 71.0° / 109.0° / 191.0° / 229.0° / 311.0° / 349.0° |
| 三對腿的中心 | 90° / 210° / 330°（鏡像對） |
| 頂板（現行設計 `cad/plate_design.json`） | upper 在半徑 r=120 mm、成對角 90°/210°/330° ±β，β=9°；圓盤半徑 139.7 mm、厚 6 mm；曲柄延伸 e=5 mm |
| upper（球心，鎖上頂板後） | z=149.40（home） |
| 平台中心（6 個 upper 的形心） | (0, 0, 149.40) |
| home 姿態 | 頂板水平、每支曲柄停在 CAD 角度（水平，lower z=20）；頂板比 CAD 低 1.60 mm。曲柄角 = 0，其他被動關節不是 0 |

## 慣例（程式依賴這些定義，改動必須同步改程式與測試）

- 單位 mm；Z 朝上；世界座標 = STEP 座標；關節角相對 CAD 匯出姿態（q=0）；**home = 頂板水平且曲柄角為 0**（rig.json `platform.home`）。
- **Pose** = `[x, y, z, roll, pitch, yaw]`（mm / deg），相對 home，繞平台中心旋轉，`R = Rz(yaw)·Ry(pitch)·Rx(roll)`。
- **腿編號**：依 pivot 方位角，從 +X 起逆時針排 `leg_0..leg_5`。CAD 裡沒有任何資訊說明哪顆 CAN 位址驅動哪條腿（`motor_id: null`）。
- **軸向號**（決定各關節角的正負號）：A 從減速箱指向 hub（朝外）；Rc 從 pivot 指向 lower；R1、R2 跟 A 同向；Rr 從 lower 指向 upper；R3 跟 Rr 同向；正角度依右手定則。
- **曲柄角**是減速箱輸出端的角度；馬達角 = N × 曲柄角，N = 16（同向）。

## 逆運動學（`web/kin/`，closed-form，沒有迭代）

1. A：`|T(upper) − L(θ)| = rod_len`，L 繞 A 旋轉 → `a·cosθ + b·sinθ = k`，有兩個解。
2. Rc、R1：讓連桿方向對準 upper（Paden–Kahan 子問題 2）。
3. Rr、R2：把 R3 軸方向映射到平台要求的方向（PK2）；R3 用 PK1 解出。
4. 每個子問題都有兩個分支，取**最接近上一次 q** 的那個。單次呼叫中只要任何關節跳超過 20°，就把這步 pose 二分細分，確保分支連續。
5. 閉合驗證：mount 必須與 `Tp·M_i` 重合（M_i = 頂座從 CAD 擺位到鎖上頂板的變換；位置 1e-6 mm、旋轉 1e-5 rad）。任何一步失敗就整個回滾（transactional），並回報哪幾腿失敗。

## 頂座與頂板的約束（`twin/mating.py`）

CAD 檔裡的頂座只是順著連桿擺著，**沒有組裝到頂板**。真正的約束是螺栓：頂座頂面有 3 個 M3 孔（r 1.6，等邊 25.98 mm，平行 R3），頂板有 6 組同形的通孔（r 1.8）。鎖合 = 頂面貼頂板底面、孔同軸，殘差 0 mm，六腿一對一。鎖上後 R3 = 頂板法向（垂直）。

## 約束全貌（由 3D 模型直接求出）

| 約束 | 來源 | 現行設計的情形 |
|---|---|---|
| 可達 | 腿長方程（RUS） | 純升降約 −40～+80 mm |
| 關節極限 | 每個關節單獨掃 360°（`npm run limits`） | R1 單側 25.66°（`crank_yoke/clamp_a` × `rod/end_plate_a`，成對鏡像）；R2 ±125.8°（`fork/half` × `rod_yoke/clamp_a`）；A、Rc、Rr、R3 整圈自由 |
| 零件碰撞 | 零件級網格（`web/collide/engine.js`），間隙要求 ≥ 1.5 mm | home 無碰撞；最小間隙 2.00 mm（叉 ↔ 頂板，設計間隙） |
| 條件數 / 剛性 | Jacobian（曲柄角 ↔ 姿態，旋轉以 L=100 mm 正規化） | home σ_min 6.3e-3、κ 5.7；任務空間內最差 σ_min 5.2e-3、κ 7.4 |

32 個方向的約束地圖（`design/evaluate.mjs`；s=1 = 任務空間 ±25 mm / ±15° / ±20°）：r=110、β=29° 時 25 個方向到 1.5 倍範圍都沒有碰到任何約束，最先擋住的是**下半部**：連桿撞到自己那腿的 `drive/motor_block`（下降＋傾斜時曲柄約 40°）以及 R1 極限（`docs/process/41`）。現行頂板（β=9°、e=5）只剩 R1 極限擋住：最差方向 s=0.51（212 條射線），各軸 z −20 mm、roll −9.9°、pitch ±10.7°，其餘超過任務空間（`docs/mechanics.md` §5）。

## 頂板設計研究（`design/study.mjs`、`threshold.mjs`、`select.mjs`）

變數：upper 半徑 r、成對半角 β、曲柄延伸 e。原設計 r=90.9、β=8.3° → home 就互撞（同對 `rod_yoke/clamp_a`）。第一輪掃描（`docs/process/36–37`）：

- β 是主導變數；r 只有小幅影響（r 90→130，σ_min +14%，但頂板面積 ×1.86、慣量更大）。
- β 越大工作空間越大，但剛性越低；β≈40° 接近奇異（κ 上千）。
- 第一輪規則：在「整個任務空間無碰撞（s_min ≥ 1）」的設計中選剛性最高的 → r=110 mm、β=29°（s_min 1.01，κ 7.4）。
- **現行規則：β 取最小的無碰撞值（剛性最高）**，再在 (e, r) 上用 Q = J·s_min² 選 → **r=120 mm、β=9°、e=5 mm**：剛性 ×7.4 / ×7.1、κ 2.8、最差方向工作空間 0.51。完整過程、數字與備選見 [`mechanics.md`](mechanics.md) §5。

## 已知的機構特性

- 上萬向節：鎖上頂板後 R3 垂直，home 時連桿與 R3 夾 38.4°（現行頂板，`rig.json` legs[].check.home_Rr_vs_R3_deg），任務空間內沒有 gimbal lock（舊結論「home 處 gimbal lock」來自未組裝的 CAD 擺位，已推翻）。
- **還沒建模**：減速箱背隙與皮帶彈性、Type-II 奇異面的完整分布（條件數只在取樣點上算）。馬達力矩極限與動力學見 [`mechanics.md`](mechanics.md)。
- 傾倒（裝配分支翻越）的風險原理見 [`hardware/lessons-from-1.0.md`](hardware/lessons-from-1.0.md#d-機構與安全--原理適用數值要用-20-幾何重算)；2.0 的 Type-II 奇異面還沒計算。
