# 相機

| 項目 | 值 | 來源 |
|---|---|---|
| 型號 | DECXIN-2633V2（德创信），USB UVC，免驅 | 購買頁 |
| 感光元件 | 全域快門，1280×960（4:3），120 fps；130 萬像素 | 購買頁（感光元件型號未標示） |
| 鏡頭 | 102° 無畸變（另有 77° 版本） | 購買頁；**102° 是對角還是水平沒寫**，模型假設是對角 |
| 板子 | 38×38 mm（看起來），四角各一孔 | 照片目測，未量；與 CAD 替身同規格 |

## CAD 與模型

- `cad/camera.step` 是**替身**：ELP-USBFHD01M-L21 的原廠模型（同為 38×38 板），用來定位置。名稱 `frame/camera/…`，靜止件。
- 光學參數放在 `twin/camera.py` 的 `SPEC`，build 時寫進 `rig.json` 的 `camera`。無畸變 = 直線投影，所以用針孔模型；針孔放在替身鏡頭前緣（z=42.9，軸 = 板中心的 +Z），真實入瞳位置未知（誤差幾 mm）。
- 推得 FOV：水平 89.3°、垂直 73.1°。影像 +x 假設沿世界 +X（感光元件長邊方向在實板上未確認）。
- Viewer：`twin.eye()` 或 `?eye` 從相機位置看出去（純針孔，不畫折射），`twin.view()` 回到一般視角。

## 控制頁的 Camera 面板（`web/control/panels/camera.js`）

畫面依 `hello.kind` 決定來源，一個頁面一個 hub、一種 kind：

| kind | 畫面 | 模組 |
|---|---|---|
| `real` | **真實相機**：hub 的 `/api/camera/stream`（`host/camera/camproxy.py` 轉送 camd 的 MJPEG：灰階 640×480，camd 上限 5 fps）；沒有疊圖、不補任何方向偏移（+x、102° 對角或水平仍待確認，見 CLAUDE.md〈待使用者決定〉） | `web/control/panels/livecam.js` |
| `sim`、`emu` | 沒有實體相機：同一個場景用針孔模型再渲染一次（不畫折射） | `eyeview.js` |

- **不退回模擬畫面**：real 的相機拿不到（camd 沒開、裝置掉了、名額滿）、串流結束、或 `policy.camera.stall`（3 s）沒有新幀時，面板顯示原因（問一次 `/api/camera/status`），每 `policy.camera.retry`（2 s）重連；退回模型畫面會讓人誤以為在看實景。`<img>` 吃 MJPEG 在 hub 結束串流時沒有任何事件、會停在最後一幀，所以 `livecam.js` 用 `fetch` 自己按 `Content-Length` 切幀、畫進 canvas。
- **只在看得到時佔名額**：面板收合、捲出視野、瀏覽器分頁隱藏時中止串流（proxy 同時 2 個客戶端、camd 3 個，每個開著的控制頁分頁各佔一格）。camd 靜默超過 `camproxy.UP_TIMEOUT`（5 s）時 proxy 結束該串流並放出名額，頁面的重連才不會誤讀成「名額滿」。
- 回放頁的 eyecam（`web/replay/eyecam.js`）與 agent 頁的 `twin.eye()` 仍是模型畫面：錄製檔沒有影像、agent 頁唯讀。

## 兩片壓克力（PMMA，n≈1.49）

相機往上依序穿過 `frame/cover`（2 mm，z 47–49）和 `platform/moving_plate`（6 mm）。平行平板不改變光線在空氣中的角度，只做側移，入射角愈大側移愈大：

| home 時頂板上表面（z=183.1）的視野半寬 | 水平 | 垂直 | 對角 |
|---|---|---|---|
| 針孔直線投影 | 138.5 mm | 103.9 mm | 173.2 mm |
| 經兩片壓克力折射 | **134.9 mm** | **101.5 mm** | 168.2 mm |

- 頂板半徑 140 mm（Ø280，`cad/plate_design.json`）：以上表半寬計，**水平方向每側約 5 mm、垂直方向每側約 38.5 mm 在畫面外**。如果把板子轉 90°，就換成另一個方向露邊。
- 頂板傾斜時，中心光線的側移：10° 約 0.35 mm（6 mm 板）。要用影像做量測時，必須把這項系統誤差放進模型，或靠標定吸收。
- 沒有建模的部分：每個表面約 4–5% 的反射（4 個面，斜射時更多），以及燈光經 cover 反射造成的鬼影或眩光。cover 距鏡頭只有 3.5 mm，鏡頭本身的倒影也可能出現在畫面裡。
- 畫面四角被頂座擋住（`docs/process/113`）。

## 視覺管線（`vision/`，實機相機 → `hw.camera.Frame`）

實機要的是把 USB 相機的畫面變成濾波器吃的那個東西：`Frame(t, ready, px, truth, d_px)`（單位同 `plant/sensor.py`：`t` 曝光時刻、`ready` 主機拿到的時刻、`px` 球心像素〔模型座標：像素 i 涵蓋 [i, i+1)〕、`d_px` 外框短軸）。`truth` 是 NaN（實機沒有真值），`xy` 留給主機（`host/session/modes.py`）。**全部沒有碰過實機**：以下精度是對模型畫出來的合成影像量的，真實光學、打光與球的外觀要在實機上重量（`vision.snap`、`vision.validate`、`ident.camlatency`）。

| 檔 | 做什麼 |
|---|---|
| `source.py` | `UsbSource`（OpenCV：像素格式、解析度、fps、緩衝 1、手動曝光**全部明講**，讀回驅動答的，不符就報錯而不是默默降級）、`VideoSource`（錄影重播：`virtual` 以檔案時鐘決定性地播，或 `pace=clock` 對著一個時鐘播）。時間戳：驅動給的緩衝戳（V4L2 有，AVFoundation／DirectShow 多半是 0）映到主機時鐘（`StampMap`：receive−stamp 的滾動最小值，戳永不晚於到達），沒有就用接收時間；用了哪種記在 `stamp`（driver／host） |
| `detect.py`、`ellipse.py` | 找球，**只認球體幾何、不假設背景亮暗**（球可比背景亮或暗，同一圈輪廓兩者都有也行）：種子（大球用 Hough 圓、小球用 top-hat／black-hat 連通元件）→ 由相機模型得出**該位置球應有的橢圓**（沿主點徑向拉長 1/cos 離軸角），沿 64 條射線取**梯度沿射線方向**（正負號不拘）的邊，偏好靠近預期半徑者，每條兩個候選 → RANSAC 找最多射線同意的那個橢圓 → 繞著擬合橢圓收窄再取一次邊、穩健橢圓擬合（印刷標記壓在邊上、眩光、雜邊成離群點）→ 驗證是球的輪廓（軸比 × cos 離軸角 ≤ 1.2、大小在範圍、外框缺口 ≤ 150°）→ **由橢圓的錐面還原球心**（橢圓中心不是球心的像：離軸 θ、角半徑 α 差約 tanθ·sec²θ·α²，板邊上乒乓球 5.6 px；`px` 是 `Camera.project` 的，`d_px` 是 `Camera.diameter` 的短軸）。有先驗（上一幀外推）就直接追蹤。信心 = 內點比 × 邊強度／球面內部雜訊 × 橢圓殘差；低於 0.5 就是沒看到（px=None）。`decoys`：印刷標記該在的位置，剔除（暗球逆光時必要）。換背景量測（`bench/results/2026-12-12-detect/bgswap.py`：實拍網球依透視貼到隨機背景，800 張）：首次找到 98.2 %（改寫前 67.5 %）、追蹤 99.8 %（73.5 %）、認錯 0.4 %（4.4 %）、無球誤認 0.4 %（1.6 %） |
| `ballgate.py`（`control/`） | 看到的是不是板上那顆球，只在這裡決定（`Balance.frame`）：視直徑算出的高度（>20 mm 在空中、< −30 mm 不是球）、可達性（離上次採用的位置 ≤ 15 mm + 2 m/s × 經過時間；不比濾波預測：推擊是衝量、且被別的東西帶走的濾波器會預測那個東西）；搆不到或超過 50 ms 沒採用時要連續兩幀一致才採用，若換到了原目標到不了的地方，濾波器重新起算 |
| `sensor.py` | `VisionSensor`：執行緒讀、偵測、佇列（有界，滿了丟最舊並計數）；主機每 tick 呼叫 `update()`，與模擬的 `Sensor` 同介面（`host/session/runner.py` 不變）。`t` = 戳 − `stamp_lag`（量到的曝光→戳延遲，沒量就是 0）；`ready` = 偵測完的時鐘。相機死掉（`UsbSource` 連續 5 次抓不到／解不出幀）→ 下一次 `update()` 丟例外，不是「球一直看不到」。主機時鐘（`--camera` 在 live host 上是 plant 的時鐘）重來（重建機台）或停住（Pause）時重新對時（`reanchored`；Pause 後的殘差 ≤ 一個 chunk，4 ms × timescale）；實機相機的 session 不寫快照（`snapshot.keep`）。`report()`：frames／found／dropped（驅動戳的缺口、佇列滿）／偵測 ms／ready−t |
| `latency.py`、`fakes.py` | H7，見 bringup.md §4 |
| `synth.py`、`markers.py`、`validate.py` | 合成影像（模型的針孔＋兩片壓克力光線追蹤的球、印刷標記畫在球**上面**〔板在鏡頭與球之間，墨水不透明〕、眩光、天花板、PSF、動態模糊、散粒＋讀出雜訊、8 bit）與精度表 |
| `avsource.py`、`avprobe.py` | **#550 的實驗，預設不啟用**：OpenCV 的 macOS 後端把擷取格式寫死成 32BGRA（`CAP_PROP_FOURCC` 在 macOS 沒作用），felix 的 camd 閒置時約 60 % 核心花在系統擷取圖的 `VTPixelTransferSessionTransferImage`（2026-12-13 sample）。`AvSource` 用 PyObjC 的 AVFoundation 直接要 `2vuy`／`yuvs`／`420v`／`420f`，`camd --capture av:<格式>` 啟用；`python -m vision.avprobe`（felix、Terminal.app、camd 停掉、REAL 空檔）逐格式量 fps、CPU、畫面差異。量到有效才把 PyObjC 列為依賴 |
| `remote.py` | host 端的 camd 球頭（`RemoteSensor`）。**#550：host 只在球試驗需要時訂閱**（`lazy=True`；camd 的第一個訂閱者把相機切到 120 fps 的 ball profile，閒置時在 felix 約 0.77 核心）：`acquire()` 開一條執行緒訂閱（camd 重開相機約數秒才回 ok，tick 不等）、`release()` 在最後一個持有者放手時退訂（camd 回 30 fps board profile）；`phase` = idle／opening／live，`report()` 的 `open_s` 是最近一次的 ok／第一幀秒數（profile 切換的量測）。試驗（`host/served/realmodes.py` `start`）在算回家路徑時就開、安裝前等第一幀（`READY_S`，沒開起來就明講拒絕，不默默降級）、結束時由 `realhold.locked` 放掉；就緒閘把 idle／opening 當可啟動。靜止時沒有球幀，所以 spot 學習只在試驗內累積 |
| `cli.py`、`snap.py` | `--camera usb:<i>｜video:<檔>｜camd`；第一次看實機影像（`python -m vision.snap` 存疊了外框的 jpg） |

**接上主機**：`host/server.py --camera usb:0`（`host/served/realsensor.py`）；預設 `none`，emu 用 `--camera emu`（模擬器行程的 sensor）。

### 精度（`uv run python -m vision.validate`，felix／oscar，球 20 mm 半徑，1280×960，預設成像：PSF σ 0.7 px、讀出雜訊 2 灰階＋散粒、曝光 2 ms）

對 `Camera.project`／`diameter` 的真值，濾波器假設 0.6 px（`FlightSpec.px`、`d_px`；模擬相機 0.3／0.5）。miss = 無偵測；outlier = 像素誤差 > 3 px（**全表 0**：寧可沒看到也不給錯的）。

| 條件 | 幀 | miss | px 偏差 u/v | px rms | d 偏差 | d rms | px rms ÷ 0.6 |
|---|---|---|---|---|---|---|---|
| 離板 20 mm（d≈150 px） | 18 | 0 | −0.03/+0.00 | 0.11 | −0.82 | 0.20 | 0.19 |
| 100 mm | 18 | 0 | −0.06/+0.06 | 0.14 | −0.89 | 0.29 | 0.23 |
| 300 mm | 18 | 0 | −0.01/+0.00 | 0.06 | −0.94 | 0.17 | 0.10 |
| 800 mm（d≈27） | 18 | 11 %* | −0.01/+0.03 | 0.07 | −1.17 | 0.14 | 0.12 |
| 1500 mm（d≈16） | 18 | 11 %* | +0.01/+0.01 | 0.06 | −1.25 | 0.13 | 0.10 |
| 讀出雜訊 4／8／16 灰階 | 24 | 0／12／71 % | ≤0.01 | 0.10／0.10／0.07 | −1.0／−1.0／−1.5 | 0.26／0.30／0.14 | 0.16 |
| PSF σ 1.0／1.5／2.5 px | 24 | 0／4／62 % | −0.02／−0.03／−0.23 | 0.11／0.18／0.35 | −1.3／−2.0／−3.2 | 0.31／0.55／1.39 | 0.18／0.30／0.58 |
| 動態模糊 L=2／4／8／16 px | 18 | 0／0／0／100 % | ≤0.04 | 0.09／0.12／0.18／– | −1.1／−1.6／−4.3／– | 0.19／0.34／0.76／– | 0.15／0.20／0.31 |
| 球 乒乓／高爾夫／網球（150 mm） | 18 | 0 | −0.02～−0.08 | 0.07／0.18／0.10 | −0.97／−0.92／−0.79 | 0.19／0.30／0.19 | 0.12／0.30／0.16 |
| 頂板傾斜 6°/−5°/10° | 24 | 0 | −0.02/+0.04 | 0.08 | −0.95 | 0.23 | 0.14 |
| 球蓋在印刷標記上（亮球） | 30 | 0 | −0.04/+0.03 | 0.13 | −0.78 | 0.29 | 0.22 |
| 暗球逆光＋decoys | 30 | 0 | 0.00 | 0.02 | +0.08 | 0.05 | 0.04 |
| 追蹤（先驗偏 2 px，3 %）vs 重新搜尋 | 36 | 6／6 % | ±0.04 | 0.17／0.11 | −1.0 | 0.29／0.27 | 0.28／0.19 |

\* miss 全在 (0,0)：球正好在鏡頭軸上，被**中心那顆印刷標記遮住**（球 d=16–27 px，標記 d=28 px）：物理遮擋，不是偵測器的錯；標記的大小與佈局是**[open]**，建議半徑 ≤ 2 mm 且避開畫面中心，或接受幾 % 的遮擋（模擬的 `Sightline` 不把標記當遮擋物）。

結論：
- **像素**：偏差 ≤ 0.06 px、rms 0.06–0.18 px（濾波器假設的 0.6 的 10–30 %），到動態模糊 L = 8 px、PSF σ 1.5 px、讀出雜訊 8 灰階仍然成立；球心的錐面還原讓離軸偏差歸零（不還原：板邊 5.6 px 系統誤差，是 0.6 px 噪聲的 9 倍）。
- **d_px 有 −1 px 的系統偏差**（−0.8～−1.3；PSF 與動態模糊越大越負：σ 1.5 → −2.0、L 8 → −4.3）：最陡邊落在朗伯球的邊緣暗化（朝內）。d_px 當噪聲 0.6 px 的濾波器吃偏差：1.2 m 處（d≈19）−1.2 px ≈ 6 % ≈ 70 mm 距離偏差，比 0.6 px 噪聲造成的 3 % 還大。**不在偵測器裡偷補**：`DetectorSpec.edge_bias`（每邊向外 px，`--edge-bias`）預設 0；合成場景的最佳值約 +0.5 px/邊（使 d 偏差 ≈ 0），**實機要用已知大小的球放在已知高度量**（模型給 d，差的一半就是 edge_bias），再用。
- **動態模糊與曝光**：像素在 L ≤ 8 px 內仍準，d_px 先壞（L 4 px −1.6、8 px −4.3、16 px 全 miss：外框不再是橢圓）。L = v·曝光·f/距離：乒乓球離鏡頭 365 mm、2 ms 曝光，L 8 px = 2.25 m/s；近板高速（Return 的 5 m/s 以上）需要曝光 ≤ 1 ms 與足夠的光。**手動曝光不是選項而是前提**：自動曝光在室內會拉到 8 ms 以上（`--cam-exposure-ms`，`vision.snap` 印驅動讀回的值）。
- **算力**（CPU ms，oscar 全載，只是量級）：重新搜尋 13 ms（1280×960；> 一幀 8.3 ms：只在起頭與丟球後發生，期間掉幀並計數）、追蹤 1.4–1.9 ms（日常）。
- 偵測器沒有時間記憶以外的狀態；不跑 numba，都是 OpenCV 的 C 核心。

### 校正板（`cad/calibration_plate.step`、`vision/plate.py`，使用者 2026-12-04）

**現行校正板（2026-12-04 起整套切換）**：`host/sense/marker.py` `BOARD = PLATE_TARGET` 是系統唯一的板子定義，模擬相機（`MarkerSensor`）、`camd`、`boardcal`／`skipwatch` 的 CLI（`--square` 預設 15）、`geomrec` 的姿態規劃都從它來；`Target()` 的預設值（12×9、19.5 mm、5×5）只代表「沒存 target 的舊校正檔」與通用演算法測試，不是現行板。舊的背板圓盤與紙板印表流程已退役：板子本身就是定位件（六個 Ø6 孔套在各座最內側 M3 螺絲頭上，頭 Ø5.5，單邊間隙 0.25 mm，小於螺絲在孔內的 ±0.3 mm 散布；板厚 1 mm，螺絲頭要高過 1 mm 才穿得出孔來定位：**會不會卡住、頭高夠不夠，要實物試套，文件裡沒有這兩個數字**）；放回去的位置誤差由 `place`（x, y, yaw）重擬補，見 bringup §4.2。

1 mm 薄板、Ø250、三個平邊（各對應一組馬達座）、六個 Ø6 孔，放在透明頂板上方，相機由下往上看，**圖案印在板的下表面**（貼著頂板，即 `Target.surface = "top"`）。圖案 = ChArUco 18×18 格、方格 15 mm、標記 9.75 mm（比例 0.65）、4×4 字典（250），格點角落置中，只印完整落在板內、且離六個孔心 ≥ `HOLE_KEEP`（4.5 mm）的方格（`Target.plate` = 畫版面用的方格邊長，非布林）：168 格、289 個角點中 137 個印得出（`Target.usable()`），其餘不存在；邊緣缺方格的角點偵測會偏 0.12–0.2 px（其他角點的 4 倍），所以 `detect`、模擬相機、姿態規劃（`geomrec.in_view`／`seen_corners`，門檻 `MIN_SEEN` = 可印角點的 80 %（板上 110））、camd 狀態的 `of` 都只算 `usable` 的。**哪些方格有印由設計值（`Target.plate` = 畫版面用的 15 mm）決定，不隨量到的尺寸變**：`Target.square` 是量到的、只管尺度；量到 15.05 不會改網格（18×18）或 id，不然卡尺的一個抖動就換板。選擇依據與合成實驗數字全在 `vision/plate.py` 的模組說明（方格 15 mm：角點 134 對 68、位姿誤差 1/2–1/3、`boardfit` 的 1σ −27 %；偵測器參數不用改）。

**印製**：`uv run python -m vision.plate [-o DIR]` → `plate_a3.pdf`（A3 直式、向量、1:1，附切割線、中心刻度、100 mm 量尺）與 `plate_art.svg`（鏡頭看到的那一面：x 向右、y 向下，不鏡射）。**百分之百列印，先量量尺**（印表機會縮放時，`--printer-scale 0.975` 讓整張圖預放大 1/0.975，量尺在檔案裡是 102.56 mm、印出來才是 100；ibon 實測約 97.5 %，縮放比例以量尺為準）**；方格量到的邊長要餵 `--square`**（`camd`、`boardcal`、`skipwatch baseline` 都吃同一個值；`boardcal`／`skipwatch` 會拿錄製檔 `info.json` 裡 camd 當時的 target 比對，不一致就停下來講）。`ident/` 的模擬與離線分析讀 `MARKS`（設計值 15 mm，不含量到的尺度）：印刷尺度偏差大時，那些分析的角點位置會差同比例，要先在該路徑改用存下來的 target。馬達座在三個平邊之外，home 時不擋板子，只有視野（±141 × ±106 mm）限制（docs/process/477）。

**沒碰過實機**：真鏡頭的模糊與雜訊、印刷尺度與平面度未量；實機畫面比 σ 0.8 px、2 灰階更銳更靜時，`SQUARE = 12.0`（22×22 格、231 個有效角點，對現行 137）是下一步（換方格尺寸 = 換 `SQUARE`，整套自動跟：`BOARD`、N_IDS、CLI 預設）。舊校正檔：沒存 target 的當舊紙板（`PAPER_BOARD`，它們本來就是），存了 target 的照存的；拿新板的畫面去對舊檔會停下來講（`sense.board.map` 長度對不上、角點 id 超出儲存的板子），要重擬。舊板的錄製檔（88 角點）與 `homing.json`／`legmap.npz` 不能用新板重算。

### 實機 bring-up 的順序（相機到手後）

1. `uv run python -m vision.snap --camera usb:0 --out <snap.jpg> --polarity either`：看影像（結構要親眼看過）；回報驅動協商的模式（1280×960 MJPG 120 fps？）、戳來源（driver／host）、曝光讀回。決定**球的極性**（亮：打光在相機側；暗：逆光）與標記／眩光會不會被當成球。極性定了就固定（`--polarity bright|dark`），暗球要給 `decoys`（`vision/markers.py`：印刷標記依主機相信的頂板位姿投影）。
2. 重量 §精度表的 d 偏差與 edge_bias（上），曝光與打光到 L ≤ 4 px。
3. `ident.camlatency flash`（bringup.md §4）：τ̂ ≤ 30 ms 才往下；量到的戳延遲餵 `--stamp-lag`。
4. 內參（f、主點）§4.1，標記上的 `ident/`。
