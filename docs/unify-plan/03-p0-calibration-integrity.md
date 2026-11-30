# 03 P0：校準寫入完整性（資料遺失 bug、單一寫入 API、歷史快照）

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：零點套用的唯一入口是 `calrun.zero.apply`（12 §3.5、00-R2）；P4.1a（`host/paths.py`）排在 P0.1 之前（10-C12，00-README §7 的 M0）。

> 本章是 P0 的執行章。基準：oscar `main` = `3ba6e417`；felix 主 checkout `7fb8fb62`；felix 正在跑的 daemon 來自 `~/tmp/sp2/z-wt`（HEAD `004825d7`）。
> 本階段代碼唯讀：本章只寫「要做什麼、怎麼驗」，沒有改任何程式、沒有跑測試或建置。
> 證據寫法：`路徑:行號` 是 oscar `main` 上讀到的內容；felix 的事實寫明跑過的 `felix <cmd>`。凡與設計稿不同，都收在第 9 節。
> 專有名詞保持原文（`CalStore`、`rev`、`pending`、`ORIGIN`、`CRC`），其餘用白話。

---

## 1. 目標

一句話：**讓校準檔永遠不會因為任何一個寫入者而掉資料、被舊資料蓋回去、或在 ORIGIN 已下但檔案沒存的狀態下被丟著不管**，並且讓每一次改動都留得下來、查得到、回得去。

具體要修的 5 個問題（每個都有證據）：

| 編號 | 問題 | 證據 | P0 的解法 |
|---|---|---|---|
| B1 | **資料遺失**：`calib.save` 只寫 7 個 key，會把 bring-up 的 `can`、`h5`、`leg_map`、`homing`、`level`、`servo`、`latency`、`camera`、`ball`、`rally`、`validation`、`steps`、`seq` 全部洗掉 | `host/cal/calib.py:81-83`（`to_json` 7 key）、`host/cal/calib.py:162-176`（`save` 整檔重寫，無鎖無合併） | 唯一寫入者 `CalStore`：讀出→改指定 key→寫回，其餘 key 原樣保留；加檔案鎖、`rev`、歷史快照 |
| B2 | **sign-off 形同虛設**：`legmap` 步驟不帶 `--confirm` 也算通過；測滿四欄後 `signed_off` 被自動刪掉；非 identity 的扁平檔不需要 `signed_off` 就能開實機 | `ident/step_homing.py:87-91`（`warn=not ok_user`，`Outcome.ok` 把 warn 算通過 `ident/calfile.py:60-62`）；`ident/calfile.py:172-179`（`_measured` pop）；`host/cal/calib.py:130-138`（只擋 placeholder／identity）；`tests/test_calib.py:108-111` 把「measured 檔不需 sign-off」寫成規格 | `signoff` 記錄綁定 `(legmap, sign)` 雜湊；新格式必須有符合的 `signoff` 且 `leg_map.confirmed`；舊扁平檔要 `meta.signed_off is True` |
| B3 | **後面的 bring-up 步驟把 host 剛做的 rezero 蓋回去**：每次 `record` 都對全部既有段落重跑 `derive_host`，`turns` 又從 `homing.turns` 重新推導 | `ident/calfile.py:138`（`record` 呼叫 `derive_host`）、`:161-163`（`d["turns"]` 取自 `homing`）；`:118-128` `CalFile` 開檔時讀一次、存檔時整份覆寫 | `derive_host` 只從本次 outcome 帶來的段落推導；寫入走 `CalStore` 並檢查 host key 的 `host_writes`；被 host 改過的步驟標 `stale` |
| B4 | **rezero 失敗時機器和檔案不一致**：ORIGIN 已經讓 G474 重新標號、`m.calib.turns` 已是新的，但檔案沒存；docstring 卻說「the machine, then, is as it was」 | `host/cal/rezero.py:89`（每輪 `m.origin`）、`:93-94`（全部腿 1° 內才存）、`:99`（三輪後 raise）、`:63`（docstring）；`host/served/realmachine.py:162-189`（`origin` 先改 `self.calib`）；`firmware/g474/core/fw_config.c:1-3`（韌體不跨 reset 保留任何東西）、`:102-134`（`fw_origin` 只動 RAM） | rezero 加 journal（`pending`）：先 `begin`、再 ORIGIN、驗證後 `commit`；任何失敗用 `ORIGIN(floor0)` 回滾並 `abort`；owner 開機時依 G474 回報的 CRC 自動 `reconcile` |
| B5 | **trim 不一定存檔**：`|zero| > MAX_ZERO` 時只改記憶體，另寫一個沒人讀的 `zero-unbounded.json` | `host/legs/ops.py:91-92`（條件存檔）、`:93-98`（記憶體照改、孤兒檔照寫）；`host/cal/calib.py:42`（`MAX_ZERO = 0.2`） | 一律存：範圍內寫 `zero`，超出範圍寫 `trim_pending`；刪除 `zero-unbounded.json` 寫入端 |

另外附帶收斂兩件事（同一個資料面的重複）：

- `TURN = 2π/16` 有 4 份定義（`host/cal/rezero.py:29`、`host/emu/rig.py:26`、`host/cal/boardhome.py:43`、`tests/test_g474c_app.py:22`）→ 一份，放 `host/cal/calib.py`。
- `calibration_sha` 有 2 份逐位元相同的實作（`host/served/realrecord.py:138-141`、`host/legs/run.py:30-36`）→ 一份，放 `host/cal/calstore.py`。
- 校準檔沒有記錄「是用哪個幾何量的」：oscar 的 `web/assets/rig.json` 曲柄還是 68.8（gitignored、過期），felix 是 108.6；校準的 `turns`／`zero` 離開當時的曲柄幾何就沒有意義 → 加 `geom` 戳記並在開機閘比對。

## 2. 範圍／不做

**做（P0 全部在 closure 外、不碰硬體）：**
- 新增 `host/cal/calstore.py`、`host/cal/calhist.py`、`host/calsign.py`、`host/cal/calcli.py`、`tools/calimport.py`。
- 修改 `host/cal/calib.py`、`host/cal/rezero.py`、`host/served/realmachine.py`、`host/served/realsession.py`、`host/machsel.py`、`host/served/realrecord.py`、`host/legs/ops.py`、`host/legs/run.py`、`host/legs/daemon.py`、`host/emu/rig.py`、`ident/calfile.py`、`ident/bringup.py`、`host/cal/boardhome.py`、`ident/step_homing.py`（只改提示文字）。
- 新增／修改測試（第 6 節總表）、更新 `docs/bringup.md`、`docs/entrypoints.md`（各一段）、`docs/architecture.md:255` 的校正閘一句。

**不做：**
- 不碰 155（實測 159）檔簽章 closure；`host/__init__.py` 在 closure 內（它是空檔），所以**也不改**；新模組不需要改 `__init__`（見 5.1 的 F14）。
- 不加任何 wire 訊息、不改 hwc/1 schema、不動 `hw-console`（`calibration_sha` 仍是 run 的 `meta`（`hwc/run.py:30` 的自由 mapping）裡的字串）。
- 不做 WebSocket 動詞（`cal.*`／`calrun.*` 是 P1.7 與 P3.5，12 §3.5）、不做 sign-off 的 GUI（P3，見第 11 節的三個方案）、不做 powerrules（P1.1 會吸收 `hold_enable`）。
- 不遷移 felix 的 daemon、不停任何 felix 行程、不在 felix 寫任何檔（P0.7 的 `--dry` 唯讀；真正匯入在 P1.10／P4.2）。
- 不刪 felix 的 `calibration.pre-*`／`calibrations/` 原檔（U9，要先歸檔冷藏碟）。
- 不修 `host/cal/boardcal.py` 的 `boardcal.json`／`zero.json`（06 P3.4）。
- 不實機注入故障（H4）。

## 3. 前置依賴

| 項目 | 狀態 | 備註 |
|---|---|---|
| 無上游工作流 | P0 是第一個階段（02-architecture 的依賴圖：P0 → P1／P4.1） | `docs/unify-plan/02-architecture.md:452-478` |
| Q1：ORIGIN 是否揮發、回滾 ORIGIN 是否可行 | **已查證，不用再等**：見 5.1 F9／F10／F11 | `tests/test_g474c_origin.py:10` 已有「ORIGIN 設整圈、nothing moves」的測試 |
| 乾淨起點 | `git status` 只有 `?? docs/unify-plan/` | 動工前再確認；每個 phase 從 `origin/main` 切 |
| felix 規則 H0 | **P0 合併後、P1.10 切換前，不准在 felix 跑 `ident.bringup --real`、也不准用新版 `calcli` 寫 felix 的現行檔** | felix 的 pid 18708 仍是舊 `calib.save`（F17）；舊程式寫過會丟掉 `rev`／`signoff`，之後被新程式判 `ForeignWrite` |
| 重運算 | 一律 `sh tools/run.sh`（送 felix lane），oscar 只跑幾秒內結束的檢查 | CLAUDE.md〈運算資源〉 |

## 4. 完成定義（全部要成立才算 P0 完成）

1. **B1 關閉**：`test_host_save_keeps_every_bringup_section` 通過——對一份含 12 個 bring-up 段落的檔案做 `calib.save`，非 host key 的 canonical JSON 逐位元相同。
2. **唯一寫入者**：`grep -rn "os.replace" host ident | grep -v "calstore\|calhist"` 在校準相關檔案中為零；`grep -n "def save" ident/calfile.py` 為空；`host/cal/calib.py` 的 `save` 是 3 行 shim。
3. **歷史**：每個 `rev` 恰有一份 `history/NNNNNN-*.json.gz`；`restore(N)`、`diff(a, b)`、`calcli history --sha` 可用；舊扁平檔第一次被寫時，原位元組被存成 rev 0（actor `adopt`）。
4. **rezero**：emu 上注入「3 輪都差 2°」失敗 3 次，每次 q 回到 `q0` ±1e-6 rad、檔案 host key 逐位元不變、`last_abort.rolled_back is True`、沒有殘留 `pending`；成功路徑（第 1 輪即成功）恰好 2 次 store 寫入（`begin`＋`commit`）。
5. **reconcile**：4 個分支（檔案 CRC／新 CRC 且讀值對／新 CRC 且讀值錯／其他 CRC）都有 pure 測試；回滾 ORIGIN 失敗時 `hold_enable` 被設、`power("enable")` 以 `cal_pending:` 開頭的 `ValueError` 拒絕。
6. **sign-off**：未 `--confirm` 的 legmap 被 `machsel.gate` 拒絕（code `unconfirmed_legmap`）；`(legmap, sign)` 改動立即讓 sign-off 作廢（`stale_signoff`）；`zero`／`turns`／`current_ma` 改動不作廢；felix 現行檔形狀的 fixture 以 `legacy_signed` 通過並帶 1 則警告；`grep -rn 'pop("signed_off"' host ident` 為零。
7. **trim**：每次 trim 後「記憶體 zero ＝ 檔案 zero，或檔案 `trim_pending.zero`」；`grep -rn zero-unbounded host` 為零。
8. **常數**：`grep -rn "^TURN *=" host ident vision tests` 恰一筆（`host/cal/calib.py`）；`test_turn_single_source` 通過。
9. **幾何戳記**：用 crank_len 68.8 的 rig 去開以 108.6 蓋過戳的檔，`MachineRefused` 並同時寫出兩個長度；偏差 0.05 mm 通過。
10. **felix 歷史匯入**：`tools/calimport.py --dry` 對 felix 列出 17 筆；真匯入的測試證明位元組與 sha256 相符、來源檔 `stat` 前後不變。
11. **合併閘**：每個 commit 都過 `npm run lint`（含 closure-guard 回 `0 in it`）、`npm run test:changed`、`tests/test_repo_rules.py`（每檔 ≤ 300 行）；每個 commit 立刻 `git push`。
12. **文件**：`docs/bringup.md:26`、`:127` 的舊規則（`:117` 只是 §2 節標題，規則本文不在該行）（「measured 後 signed_off 自動離開」「measured 檔不需 sign-off」）已改寫；`docs/entrypoints.md` 有 `host.cal.calcli` 一行。

---

## 5. 現況事實（已讀碼／felix 唯讀查證）

### 5.1 設計稿事實 F1–F19 的複查結果

| # | 事實 | 證據（複查結果） |
|---|---|---|
| F1 | `calib.save` 只序列化 `Calib.to_json()` 的 7 個 key（`version, legmap, sign, turns, zero, current_ma, meta`）；tmp 檔→`fsync`→`os.replace`；無鎖、無合併 | `host/cal/calib.py:81-83`、`:162-176` ✔ |
| F2 | 3 個 host 寫入者：`rezero`（`_calib.save(new, path)`）、`apply_trim`（`|zero|≤MAX_ZERO` 才存，但記憶體 `s.calib`、`m.calib`、`host.cal`、`eng.zero` 都改）、`apply_current`（一律存） | `host/cal/rezero.py:94`；`host/legs/ops.py:91-96`、`:121-122` ✔ |
| F3 | `zero-unbounded.json` 孤兒寫入；`json`、`os`、`time` 三個 import 只為它 | `host/legs/ops.py:10-12`、`:97-98`；`grep -n "\bos\.\|\bjson\.\|\btime\." host/legs/ops.py` 只命中 97、98 兩行 ✔ |
| F4 | `CalFile` 自己有一套原子寫入（`sort_keys=True`、無結尾換行），`__init__` 讀一次 | `ident/calfile.py:108-128` ✔（`__init__` 109-116，`save` 118-128） |
| F5 | `CalFile.record` 每次對**全部**既有段落跑 `derive_host`；`turns` 每次從 `homing.turns` 重推 | `ident/calfile.py:130-146`（`:138` 呼叫）、`:148-170`、`:161-163` ✔ |
| F6 | `_measured` 在四欄都測過後 pop `placeholder`、`signed_off`；`derive_host` 不看 `leg_map.confirmed`；legmap 步驟 `warn=not ok_user`；`Outcome.ok` 把 warn 算通過 | `ident/calfile.py:172-179`、`:153-160`、`:60-62`；`ident/step_homing.py:87-91` ✔ |
| F7 | `require_signed` 只擋 placeholder／identity；非 identity 扁平檔不需 `signed_off` 就過；測試把它寫成規格 | `host/cal/calib.py:130-138`、`:77-79`；`tests/test_calib.py:108-111` ✔ |
| F8 | rezero 每輪 `m.origin(k_of)`、全部腿 1° 內才存；3 輪失敗後 raise，此時 G474 已重新標號、`m.calib.turns` 已新、`m.calib.zero` 仍舊、檔案不變；docstring 說機器沒變是錯的 | `host/cal/rezero.py:82-99`、`:63`；`host/served/realmachine.py:162-189` ✔ |
| F9 | **ORIGIN 是 RAM 揮發**；開機的 `q = residue∈[0,TURN) + turns·TURN`，所以 `floor(q/TURN) == turns` 只在開機瞬間成立；CONFIG 帶另一個 CRC 只在 `off|booting` 被接受，並重新初始化韌體 | `firmware/g474/core/fw_config.c:1-3`（「keeps nothing across a reset」）、`:56-70`（CONFIG 只在 off/booting；CRC 不同則 `fw_init` 重來）、`:102-134`（`fw_origin`：`d = (turns[i] - floor(l->q / turn)) * turn; l->q += d; l->c += d; l->cmd += d; f->turns[i] = turns[i]; f->cfg_crc = …`，只改 RAM）；`firmware/g474/core/fw_boot.c:156-157` ✔ |
| F10 | CRC 不符已經是 fail-safe：`off\|booting` 時 host 重送 CONFIG；上電時記 `config_mismatch_powered` 並回報不可清除的 `fault`；`_require_live` 在 `holds(msg.cfg)` 不成立時拒絕 `origin`、`enable` | `host/link/linkcore.py:204-217`、`:74-76`；`host/served/realmachine.py:110-118`（`status` 回 fault）、`:191-201`（`_require_live`，`:197-198` 查 `holds`）✔ |
| F11 | `RealMachine.origin`：被拒絕時還原 `self.calib`；`LinkError` 時保留新 calib（「may or may not have applied」） | `host/served/realmachine.py:151-189`（`:186-189`）✔ |
| F12 | `calibration_sha` 兩份 | `host/served/realrecord.py:138-141`；`host/legs/run.py:30-36`（後者多一層 `except OSError`）✔ |
| F13 | `TURN = 2π/16` 4 份 | `host/cal/rezero.py:29`；`host/emu/rig.py:26`；`host/cal/boardhome.py:43`；`tests/test_g474c_app.py:22`（寫法是 `2 * np.pi / 16`）✔ |
| F14 | closure 實測 159 檔；P0 觸碰的檔案**都不在內**；`host/__init__.py` 在內（空檔）；`host/plan.py` 在內 | 我用 `uv run --no-sync python -I <scratch 腳本>` 唯讀載入 `tools/closure-guard.py` 的 `closure(root, ROOTS)`：回 159；`host/cal/calib.py`、`rezero.py`、`realmachine.py`、`linkcore.py`、`machsel.py`、`realsession.py`、`realrecord.py`、`emulator.py`、`emu/rig.py`、`legs/{ops,engine,run,daemon}.py`、`wire.py`、`wiremsg.py`、`ident/{calfile,bringup,apply,live,boardhome}.py`、新檔 `calstore/calsign/calcli` 全為 False；`host/__init__.py`、`host/plan.py` 為 True ✔ |
| F15 | felix 現行檔：扁平 7 key；legmap identity；sign 全 +1；turns `[0,-1,-1,-1,0,-1]`；zero 非零；`meta.signed_off:true`、`measured:false`、note 寫「sign NOT measured (+1 assumed)」 | `felix cat ~/tmp/sp2/calibration.current.json`（鍵：`current_ma, legmap, meta, sign, turns, version, zero`）；sha256 `a0ff2c96…5c67b`（會隨 trim 變動，H1 要在切換當下重算）✔ |
| F16 | felix 17 份快照全部 `signed_off:true` | `felix` 唯讀 python 掃 `~/tmp/sp2/calibration.pre-*.json`（2）＋`~/tmp/sp2/calibrations/*.json`（15）✔；**補充 N4**：其中 12 份沒有 `current_ma` 鍵（felix 唯讀 `grep -L` 重算：12，原寫 9 已更正），所以 `calimport` 不得驗證鍵集合 |
| F17 | felix pid 18708 = `host.legs.daemon --machine real:/dev/cu.usbmodem11301 --bind 100.118.39.104 --port 8740 --runs ~/tmp/sp2/runs --ctl ~/tmp/sp2/ctl`，跑自 `~/tmp/sp2/z-wt`（HEAD `004825d7`）；環境 `SP2_CALIBRATION=/Users/chenliangyu/tmp/sp2/calibration.current.json`；felix 主 checkout `~/project/max-physical-lab/stewart-platform-2-0` HEAD `7fb8fb62` | `felix 'ps -o pid,command -p 18708'`；`felix 'ps eww -p 18708 \| grep -o "SP2_[A-Z_]*=[^ ]*"'`；`felix 'git log -1 --format=%h'` ✔ |
| F18 | `rig.json legs[i].{pivot, lower, crank_len}` 在 `lengthen`／`raise_rest` 之後才推導，所以同時編碼曲柄長度與 `crank_rest_deg`；oscar 的 `web/assets/rig.json`（gitignored）`legs[0].crank_len = 68.8000…`，過期；`cad/hardware.json` 寫 108.6、`crank_rest_deg` 16；felix `z-wt` 的 `rig.json` 為 108.6；`twin/crank.py` import build123d 與 OCP，host 不得 import | `twin/rig.py:100-101`；`twin/crank.py:25-29`（import）、`lengthen`、`raise_rest`；`cad/hardware.json:2-3`（git `4da8a573`、`b6537199`）；oscar `python3` 讀 `web/assets/rig.json`；`felix python3 … z-wt/web/assets/rig.json` → `108.60000000000002` ✔ |
| F19 | 現行檔案行數（上限 300） | `wc -l`：calib 176、rezero 99、ops 211、calfile 211、bringup 276、realmachine 239、realsession 269、machsel 129、test_calib 143、test_rezero 86、test_ident_hostcalib 105、test_real_no_sim_imports 30；`tests/test_repo_rules.py:18`（`MAX_LINES = 300`）、`:23`（`OVER = {}`）（沒有欠債名單）✔ |

### 5.2 我另外查到、設計稿沒寫的事實（會影響實作）

| # | 事實 | 證據 | 影響 |
|---|---|---|---|
| N1 | closure 走訪器把**任何深度**（含函式內的 lazy import）的 import 都算進去 | `source/closure.py:14-21`（`_imported` 走遍 `body/orelse/finalbody/handlers/cases`）、`:25-44`（`_direct`） | 新模組不能被 closure 內的檔案 import（含 lazy）；目前沒有任何 closure 檔 import 這些模組（F14），維持即可 |
| N2 | 現有測試與 emu 流程**在檔案不存在的情況下**呼叫 rezero／trim：`test_rezero.py:45-47` 設 `SP2_CALIBRATION=tmp/cal.json`（不存在）後 `rezero.rezero(...)`，`:60` 再 `C.load`；`test_legs_emu.py:66` 同樣指向不存在的檔、`:107` 做 `zero all 16` | `tests/test_rezero.py:45-61`；`tests/test_legs_emu.py:66,107` | `CalStore` 必須支援「檔案不存在時由記憶體的 `Calib` 建立第一版」（`create`／`seed`，見 7.1）；否則這些既有測試會壞 |
| N3 | trim／current／fold 都在 **legs 的控制執行緒、tick 之間**執行；G474 靜默 250 ms 會自己停 | `host/legs/ops.py:1-6`、`host/legs/engine.py:4`；`host/served/realmachine.py:230`（「holds by itself after 250 ms of silence」）；`host/emu/rig.py:9-10`（「faults a silent PC after 250 ms」） | `CalStore` 在 tick 執行緒上的鎖等待必須很短（預設 10 s 只給 CLI）；見 7.1 的 `lock_timeout` |
| N4 | 17 份 felix 快照中 12 份缺 `current_ma`、另有 5 份 `sign[4] = -1`（sign 陣列 `1,1,1,1,-1,1`，felix 唯讀重算已確認）（舊的 leg4 反向），現行檔 sign 全 +1 | felix 唯讀掃描 | `calimport` 逐位元存、不驗證；`sign` 的歷史變動是 sign-off 的證據，不能在匯入時正規化 |
| N5 | `ident/live.calibration_so_far` 對 `real:` 呼叫 `machsel.gate(spec, ctx.cal.path)` | `ident/live.py:21-30`、`:45` | 這是 bring-up 的 `can` 步驟（唯讀、開真機連線）：新閘會讓「已記錄過 `can` 的檔案」需要 `signoff` 才能再跑 `can`（見 9.4） |
| N6 | `tests/test_ident_hostcalib.py:83` 建出來的檔含 `"steps": {}`、`kind: real`、placeholder（`:83`），`meta.signed_off: true` 由同測試 `:89` 寫入，`:91` 期望 gate 通過 | `tests/test_ident_hostcalib.py:76-92` | 「舊扁平檔」的判定必須把「`steps` 為空」視為沒有 steps（見 7.2 `legacy` 定義與 9.2.4） |
| N7 | 文件把被改掉的規則寫成事實 | `docs/bringup.md:26`（「placeholder 及其 signed_off 離開檔案」）、`:127`（「placeholder 與 identity 除非 `meta.signed_off` 為 true 否則拒絕」；「`meta.signed_off`，或 measured 且非 identity」實際在 `:26`）、`docs/architecture.md:255`、`host/machsel.py:10`、`host/cal/calib.py:13,24,132`、`ident/live.py:6`、`ident/calfile.py:174` | P0.4 必須同步改這些註解／文件 |
| N8 | 既有測試匯入 `TURN`、`STILL` 自 `host.cal.rezero` | `tests/test_rezero.py:11`（`from host.cal.rezero import TURN`）、`tests/test_rezero_rest.py:12`（`STILL`）；`host/cal/boardcal.py:158,234` 用 `BH.TURN` | `host/cal/rezero.py`、`host/cal/boardhome.py` 必須用 `from host.cal.calib import TURN` 保留同名再匯出，不能刪名字 |
| N9 | `host.legs.daemon` 已 import `Session`（`host/served/realsession.py`），所以 `test_real_no_sim_imports` 的 `host.legs.daemon` 已涵蓋 calib／rezero／realsession 的 import 鏈 | `tests/test_real_no_sim_imports.py:10`；`host/legs/daemon.py:28`（`from host.served.realsession import Session`；原寫 `:26` 已更正，`:26` 是 `from host import machsel`）、`:164-168`；`host/served/realsession.py:31-38`（`rig_of` 在 `realtwin` 內部 lazy import `space.scene`，`host/served/realtwin.py:11-14`） | 新增的模組只要不 import mujoco／coal 就不會破壞該測試；仍把新模組加進清單（保險） |
| N10 | `ident/apply.py:60` 與 `ident/dryrun.py:204` 以唯讀方式建 `CalFile` | `ident/apply.py:60`、`ident/dryrun.py:204` | `CalStore.__init__` 與 `read()` **不得建立任何檔案**（鎖檔、history 目錄都延遲到第一次 `update`） |
| N11 | felix 的 `~/sp2-state` 還不存在 | `felix ls -d ~/sp2-state` → `No such file` | P0.7 的真匯入目標在 P1.10 才有；P0 只做 `--dry` |
| N12 | `daemon.py:111-112` 捕捉 `ops.api` 內所有 `Exception`；`ops.command` 也包 `try/except Exception`（`ops.py:150-173`） | `host/legs/daemon.py:111-112`；`host/legs/ops.py:147-173` | `Conflict`、`hold_enable` 的 `ValueError` 都不會殺死 daemon；仍要在 `api` 的 `trim`／`current` 分支明確轉成 `{"ok": False, ...}`（`ops.py:64-68`、`:54-58` 已捕捉 `ValueError`） |

---

## 6. 檔案格式與儲存佈局（`calibration.json` 仍是 `version: 1`）

### 6.1 位元組與雜湊

標準位元組 `canonical(doc) = json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"`，以 UTF-8 寫入與讀取（`calib.load` 目前是 `path.read_text()`，沒指定編碼：`host/cal/calib.py:153`，P0.1 一併改成 `encoding="utf-8"`）。`calibration_sha` 仍是「現行檔位元組的 sha256」，意義不變。

### 6.2 頂層 key 與擁有者

| key | 擁有者（actor 前綴） | 內容 |
|---|---|---|
| `version, legmap, sign, turns, zero, current_ma` | host 與 bring-up（依 actor 表） | 不變；`host/cal/calib.py` 驗證 |
| `meta` | `host:save`、`bringup:*` | 不變（自由格式）；`signed_off` **只對舊扁平檔**生效 |
| `kind, created, seq, steps, can, h5, leg_map, homing, level, zero_cov, servo, servo_dry, latency, camera, ball, rally, validation` | `bringup:*` | 內容不變；每個 `steps.<id>` 新增 `rev`（該次 record 產生的 rev）與 `input_rev` |
| `rev` | store | 整數、單調遞增；缺少視為 0（舊檔） |
| `write` | store | `{rev, actor, reason, at(UTC ISO), keys:[本次改動的頂層 key], host, pid}` |
| `host_writes` | store | `{legmap\|sign\|turns\|zero\|current_ma: {rev, actor, at}}`：每個 host key 的最後寫入者 |
| `geom` | store（以寫入者的 rig 蓋章） | `{ratio, crank_len_mm:[6], pivot:[[3]×6], lower:[[3]×6], rig_sha, at}`，四捨五入到 1e-3 mm |
| `signoff` | 只有 `cal:signoff` | `{by, at, rev, basis:"legmap-step"\|"operator", wiring: sha256({legmap,sign})[:16], legmap, sign, turns_at, leg_map_seq\|null, note}` |
| `pending` | `host:rezero`、`host:reconcile` | `{id, op:"rezero", actor, at, base_rev, legs, round, k_of:{leg:k}, floor0:{leg:k}, want:[6], old:{turns,zero,crc}, new:{turns,zero,crc}, state:"begun"\|"unknown"}` |
| `last_abort` | `host:rezero`、`host:reconcile` | `{id, at, why, rolled_back: true\|false\|"unknown"}` |
| `trim_pending` | `host:trim`，由 `host:rezero` 的 commit 清除 | `{zero:[6]（crank rad，可超過 MAX_ZERO）, legs:[…], at, base_rev}` |

### 6.3 旁邊的檔案（都在現行檔 `P` 旁；`P = calib.default_path()`）

- 鎖檔：`P.with_name(f".{P.name}.lock")`。
- 歷史目錄：`H = P.with_name(P.stem + ".history")`。oscar 是 `design/out/calibration.history/`（`design/out/` 已被 gitignore：`.gitignore:9`）；felix 目前會是 `~/tmp/sp2/calibration.current.history/`。
- `H` 內容：
  - `NNNNNN-<YYYYmmddTHHMMSSZ>-<actor>.json.gz`：每個 rev 一份，內容是**該 rev 寫完後的完整標準位元組**（design 的 DV2）。
  - `import-NNN-<mtime>-<原檔名>.json.gz`：`calimport` 匯入的歷史（不是 live rev）。
  - `index.jsonl`：每個 rev 或匯入一行 `{rev, import_seq?, at, actor, reason, keys, sha256(未壓縮位元組), bytes, file, src?}`。
  - **目錄列表才是真相**，index 只是加速器；缺行時 `history()` 重建。
- 舊讀者相容：`calib.validate` 只讀具名 key（`host/cal/calib.py:90-127`），未知 key 被忽略，所以新檔對舊程式向下相容。

---

## 7. 新增與變更的 API（規格）

### 7.1 `host/cal/calstore.py`（新，stdlib only）與 `host/cal/calhist.py`（新，stdlib only）

**拆檔決定（補強，見 9.2.5）：** 設計稿估 `calstore.py` ≈ 240 行，但它要容納鎖、`update` 的 11 個步驟、journal 三個動詞、`restore`、`ForeignWrite` 偵測與 docstring，我估超過 280 行，貼近 300 上限（`tests/test_repo_rules.py:18`）。所以一開始就拆成：

- `host/cal/calhist.py`（≈110 行）：`canonical`、`sha`、`write_snapshot`、`append_index`、`history`、`snapshot`、`diff`、`add_import`（`calimport` 與 store 共用同一份索引格式實作，不重複）。
- `host/cal/calstore.py`（≈210 行）：`CalStore`（鎖、`update`、`begin`／`commit`／`abort`、`restore`）、`Conflict`／`ForeignWrite`、`ACTOR_KEYS`。

兩檔都**不得在模組層 import `host.cal.calib`**（避免循環；`calstore` 在 `update` 內 lazy import `calib.validate`，`calib` 在 `write_host` 內 lazy import `calstore`）。

```python
HOST_KEYS = ("legmap", "sign", "turns", "zero", "current_ma")
STORE_KEYS = ("rev", "write", "host_writes", "geom")

# actor 前綴 → 該 actor 可以改的頂層 key（以最長前綴比對；None = 除了下面「排除」以外全部）
ACTOR_KEYS: dict[str, frozenset[str] | None] = {
    "host:save":       {*HOST_KEYS, "meta", "version"},          # calib.save shim（測試、工具）
    "host:rezero":     {"turns", "zero", "pending", "last_abort", "trim_pending"},
    "host:reconcile":  {"turns", "zero", "pending", "last_abort"},
    "host:trim":       {"zero", "trim_pending"},
    "host:current":    {"current_ma"},
    "bringup:":        None,       # 排除 {"signoff", "pending", "trim_pending"}：bring-up 只准寫它自己的段落、host key 與 meta
    "cal:signoff":     {"signoff"},
    "cal:restamp":     {"geom"},
    "cal:trim-discard": {"trim_pending"},
    "cal:restore":     None,       # 全部（但被 pending 擋住）
    "adopt":           None,
}   # P3 會以「新增」方式加 "vision:lens"／"vision:board"，不改既有項

class Conflict(RuntimeError):      # .kind ∈ {"rev","locked","foreign","journal"}; .have_rev, .want_rev, .keys, .by
class ForeignWrite(Conflict): ...  # 現行檔沒有 `rev` 但 history 內有 rev>0：被不認識 store 的舊程式改寫過

@dataclass(frozen=True)
class Entry:
    rev: int; at: str; actor: str; reason: str; keys: tuple[str, ...]; sha256: str; file: Path; import_seq: int | None = None
```

```python
class CalStore:
    def __init__(self, path=None, geom: dict | None = None, *, lock_timeout: float = 10.0, fullsync: bool = True)
    path: Path; history_dir: Path; lock_path: Path
    def read(self) -> dict                    # 檔案不存在 → {}；不可讀 → CalibrationError。不建立任何檔案（N10）
    def rev(self) -> int
    def update(self, actor: str, reason: str, fn: Callable[[dict], None], *,
               expect_rev: int | None = None, guard: Iterable[str] = (), create: bool = False) -> dict
    def begin(self, op: str, actor: str, payload: dict, *, expect_rev: int | None,
              guard=("turns", "zero"), op_id: str | None = None, seed: dict | None = None) -> dict
    def commit(self, op_id: str, actor: str, apply: Callable[[dict], None], reason: str) -> dict
    def abort(self, op_id: str, actor: str, why: str, rolled_back: bool | str) -> dict
    def history(self) -> list[Entry]
    def snapshot(self, rev: int) -> dict
    def diff(self, a: int, b: int) -> dict[str, tuple]   # 頂層 key → (a 的值, b 的值)，只列有差的
    def restore(self, rev: int, actor: str, reason: str) -> dict   # 以 snapshot(rev)（去掉 STORE_KEYS）寫成新 rev；有 pending 時拒絕

def canonical(doc: dict) -> bytes
def sha(path=None) -> str | None     # 取代 realrecord.calibration_sha 與 legs/run.calibration_sha；檔案不在或 OSError → None
```

`update` 的步驟（順序即實作順序）：

1. 開 `lock_path`（`O_CREAT`），`fcntl.flock(LOCK_EX|LOCK_NB)`，每 5 ms 輪詢，最多 `lock_timeout` 秒；逾時 `Conflict(kind="locked")`。鎖檔寫入 `pid actor`（只供診斷）。**tick 執行緒的呼叫端（`ops.py`）一律用 `lock_timeout=0.05`**（N3），逾時回 `{"ok": False, "msg": "calibration busy: retry"}`，不拖慢控制迴圈。
2. `before = read()`。若 `before` 沒有 `rev` 但 `history_dir` 內有 rev > 0 的快照 → `ForeignWrite(kind="foreign")`，訊息指向 `calcli adopt`（先印 `diff(last, live)`）。
3. 併發檢查：`expect_rev` 不是 `None` 且 `guard` 內任一 key `k` 滿足 `before.host_writes[k].rev > expect_rev` → `Conflict(kind="rev")` 並點名寫入者 actor。這是**欄位層級**的樂觀併發：sign-off 夾在兩次 trim 中間不算衝突。`guard` 為空時改比 `before.rev == expect_rev`。`expect_rev is None`（記憶體裡由程式碼建構、從沒載入過的 `Calib`，例如 emu 的 `IDENTITY`）＝不檢查（見測試 `test_unloaded_calib_writes_unguarded_but_logged`）。
4. `doc = deepcopy(before)`（`create=True` 且檔案不存在時 `{}`），呼叫 `fn(doc)`。
5. `changed = {k for k in doc ∪ before if doc.get(k) != before.get(k)}`；扣掉 `STORE_KEYS` 後必須是 actor 允許集合的子集，否則 `ValueError`（程式錯誤，不是使用者錯誤）。**唯一的例外**：`create=True` 且 `before == {}` 時，host key＋`meta`＋`version` 視為「建立」，不受子集檢查（N2）。
6. 若 `legmap, sign, turns, zero` 四個都在 → `calib.validate(doc)`；只有 `bringup:*` 允許四個不全的部分文件。
7. `rev += 1`；填 `write`；對每個**改動的** host key 填 `host_writes[k]`；若 `self.geom` 不是 None 且 `legmap/sign/turns/zero` 任一改動 → `doc["geom"] = self.geom`。
8. 若 `before` 存在、沒有 `rev`、且 history 不存在 → 先把 `before` 的原位元組寫成 rev 0（actor `adopt`，自己的 index 行）。
9. 寫 `history/NNNNNN-…json.gz`（tmp → `os.fsync` → rename）。
10. 寫現行檔 tmp → `fcntl.fcntl(fd, F_FULLFSYNC)`（`getattr(fcntl, "F_FULLFSYNC", None)`，沒有就退回 `os.fsync`；專案不得依賴 macOS，`CLAUDE.md` 跨平台條目）→ `os.replace` → 對目錄 `fsync`。`fullsync=False` 只給測試用。
11. 附加 `index.jsonl` 一行。

崩潰視窗：步驟 10 之前崩潰＝多一份孤兒快照，下次同 rev 覆寫，且 `history()` 會丟掉 rev 大於現行 rev 的快照；步驟 10 與 11 之間崩潰＝index 少一行，`history()` 由目錄重建。

`begin`／`commit`／`abort`（journal）語意：

- `begin(op, actor, payload, expect_rev, guard, op_id, seed)`：一次 `update`，只寫 `pending`（及 `create` 時的 `seed`）。`op_id=None` 時產生 8 字元 hex；已有 `pending` 且 `pending.id == op_id` 時視為**同一個操作的下一輪**，原地更新（`round` 加 1、`new`／`k_of`／`want` 換新）；已有 `pending` 但 id 不同 → `Conflict(kind="journal")`。`guard` 預設 `("turns","zero")`，因為 `begin` 自己只寫 `pending`，不會推進 `host_writes.turns/zero`，所以同一個操作的第 2、3 輪不會自己和自己衝突。
- `commit(op_id, actor, apply, reason)`：一次 `update`：`apply(doc)`（改 turns／zero／trim_pending）再 `del doc["pending"]`；`pending` 不在或 id 不符 → `Conflict(kind="journal")`。
- `abort(op_id, actor, why, rolled_back)`：一次 `update`：`del doc["pending"]`、寫 `last_abort = {id, at, why, rolled_back}`；`rolled_back` 為 `"unknown"` 時**不呼叫** abort（見 7.5）。

### 7.2 `host/calsign.py`（新，純 dict 函式；模組層不 import `host.cal.calib`）

```python
@dataclass(frozen=True)
class Verdict: ok: bool; code: str; legacy: bool; msg: str; warnings: tuple[str, ...] = ()
# code ∈ signed | legacy_signed | unsigned | stale_signoff | unconfirmed_legmap | placeholder | identity | geom_mismatch

def wiring_hash(legmap, sign) -> str          # sha256(json.dumps({"legmap":…, "sign":…}, sort_keys=True))[:16]
def verdict(doc: dict) -> Verdict
def signoff(store: CalStore, by: str, basis: str, note: str = "") -> dict   # 寫 `signoff`（actor "cal:signoff"）
def geom_of(rig: dict) -> dict                # {ratio, crank_len_mm, pivot, lower, rig_sha, at}
def check_geom(doc: dict, rig: dict | None, tol_mm: float = 0.1) -> list[str]   # 回警告；不符則 raise CalibrationError
```

`verdict(doc)` 規則：

- **舊扁平檔（legacy）**＝ `not doc.get("steps")`（缺少或為空都算，N6）**且** 沒有 `leg_map` **且** 沒有 `signoff`。此時 `ok` 當且僅當 `meta.signed_off is True`（code `legacy_signed`，警告「legacy sign-off: not bound to the wiring; run `calcli signoff` after U5」）；否則 code 為 `placeholder`／`identity`／`unsigned`（沿用 `host/cal/calib.py:133-137` 現有訊息文字，並加上「set `meta.signed_off: true`」的指示）。
- **store／bring-up 格式**：
  1. 必須有 `signoff`；否則 `unsigned`。
  2. `signoff.wiring == wiring_hash(doc.legmap, doc.sign)`；否則 `stale_signoff`。
  3. `basis == "legmap-step"`：必須 `doc.leg_map.confirmed is True` 且 `signoff.leg_map_seq == doc.steps.legmap.seq`；否則 `unconfirmed_legmap`。
  4. `basis == "operator"`：只允許在「沒有 `leg_map` 段」時；否則 `unconfirmed_legmap`（有實測 legmap 就要走 legmap-step）。
  5. `meta.signed_off` 在此格式被**忽略**，出現時加一則警告。
- `signoff()`：`basis="legmap-step"` 但 `leg_map.confirmed` 不是 true → 拒絕；有 `pending` → 拒絕；`by` 為空 → 拒絕。

### 7.3 `host/cal/calib.py`（176 → ≈190 行）

- 新增 `RATIO = 16`、`TURN = 2 * math.pi / RATIO`（唯一定義；測試對照 `rig.json gearbox.ratio`，`web/assets/rig.json` 的 `gearbox.ratio` 為 `16.0`）。
- `Calib` 末尾加兩欄：`rev: int | None = field(default=None, compare=False)`、`gate: dict = field(default_factory=dict, compare=False)`。`compare=False` 讓 `calib.load(path) == c` 仍成立（`tests/test_calib.py:17`）；欄位在最後，所有位置參數建構（`host/emu/rig.py`、測試、`IDENTITY`、`tests/test_rezero.py:14`）不受影響。注意 `dataclasses.replace(calib, …)` 會帶著舊的 `rev`／`gate`——這是刻意的：`rev` 只在 store 寫入成功後才換（`replace(new, rev=doc["rev"])`）。
- `validate(raw)`：設 `rev = raw.get("rev", 0)`、`gate = asdict(calsign.verdict(raw))`（lazy import）。
- `require_signed(calib)`：`calib.gate` 非空且 `not ok` → `CalibrationError(gate["msg"])`；`gate` 為空（程式碼建構的 `Calib`）→ 退回現行邏輯（`:133-137`）。簽名不變。
- 新增 `write_host(calib, keys, actor, reason, path=None) -> Calib`：`CalStore(path, geom=…).update(actor, reason, fn, expect_rev=calib.rev, guard=tuple(set(keys) & set(HOST_KEYS)), create=not path.exists())`；`fn` 只從 `calib.to_json()` 複製 `keys`（檔案不存在時改複製全部 host key＋`meta`＋`version`，N2）；回傳 `replace(calib, rev=新 rev)`。
- `save(calib, path=None) -> Path`：3 行 shim ＝ `write_host(calib, (*HOST_KEYS, "meta"), "host:save", "save", path)`。**`host/cal/calib.py:162-176` 的寫檔本體整段刪除**，`os` 仍被 `default_path` 使用（`:142`）。
- `load`：`read_text(encoding="utf-8")`（`:153`）。
- 檔頭 docstring（`:1-25`）：改寫 sign-off 規則（`:13`、`:24`、`:132` 三處）。

### 7.4 `host/served/realmachine.py`（239 → ≈258 行）與 `host/machsel.py`

- `RealMachine.__init__`（`:35-37`）：`self.hold_enable: str | None = None`。
- `power()`（`:131`）在 `_require_live` 之前：`if action == "enable" and self.hold_enable: raise ValueError(f"enable: {self.hold_enable}")`（訊息以 `cal_pending:` 開頭；P1.1 會把它變成 powerrules 的 verdict code `cal_pending`）。
- 新方法：
  ```python
  def adopt(self, calib: Calib) -> bool:
      """採用 `calib` 為本機的校準，當且僅當 G474 回報的 CRC 就是它的（ORIGIN 已落地、但 host 在存檔前死了）。"""
      with self.cond:
          if self.msg is None or self.msg.cfg != calib.config().crc: return False
          self.calib, self.expect, self.expect_was, self.cfg_note = calib, calib.config().crc, None, ""
      return True
  ```
  （`cond`、`expect`、`expect_was`、`cfg_note` 都存在：`host/link/linkcore.py:43-47`、`:66`。）
- `machsel.gate(spec, path=None, rig=None)`（`host/machsel.py:87-97`）：`real` 時 `require_signed(load(path))` 之後，若給了 `rig` 就呼叫 `calsign.check_geom(doc, rig)`：不符 → `MachineRefused`（訊息同時寫兩個曲柄長度）；沒有戳記 → 警告。`ident/live.calibration_so_far`（`ident/live.py:27`）不傳 rig（`can` 是唯讀步驟）。

### 7.5 `host/cal/rezero.py`（99 → ≈215 行）

`rezero(session, truth, legs=range(N), path=None, keep_fraction=False)` **簽名與回傳不變**（回傳多 `"rev"`）。新流程：

1. 沿用現有的狀態處理（`:64-81`：驗 legs、必要時 `stop`、只准 `off|stopped`）。接著 `store = CalStore(path, geom=getattr(session, "geom", None), lock_timeout=…)`、`base = m.calib`、`q0 = _still(session)`、`floor0 = {i: floor(q0[i]/TURN) for i in legs}`。
2. 對每一輪 `r in 1..3`（沿用 `:82-99` 的結構）：
   - `q`（第 1 輪＝`q0`，之後重讀 `_still`）、`want`、`k_of, new = plan(m.calib, q, want, legs)`（`plan` 不變，`:34-48`）。
   - **`store.begin("rezero", "host:rezero", payload, expect_rev=base.rev, op_id=id, seed=base.to_json() if not store.path.exists() else None)` 在任何機器動作之前**。`Conflict` 在此丟出＝機器完全沒動。
   - `m.origin(k_of)`；之後 `applied = True`。
   - `session.clock.sleep(0.1)`、驗證（`read = m.status().q + new.zero_error`，`miss < TOLERANCE`）。成功：`doc = store.commit(id, "host:rezero", apply, "rezero legs …")`，其中 `apply` 只對 `legs` 逐腿寫 `turns[i]`、`zero[i]`（**其他腿的 zero 不碰**），並把這些腿從 `trim_pending` 移除（若 `trim_pending.legs` 空了就刪掉整段）；`session.calib = m.calib = replace(new, rev=doc["rev"])`；`host.cal` 照舊更新（`:96-97`）；回傳舊的 dict 加 `"rev"`。
3. 任何失敗（3 輪都 miss、`ValueError`、`LinkError`、`KeyboardInterrupt`）走 `except BaseException`：
   - 還沒 `applied`：`store.abort(…, rolled_back=False)`。
   - `applied`、link 還活著、狀態是 `off|stopped`：`m.origin(floor0)`（`q += (k − floor(q))·TURN`、`q mod TURN` 不變，所以框架精確還原：`fw_config.c:107-134`、F9）；之後 `m.calib = replace(m.calib, zero=base.zero)`（保留 origin 後的 `turns`，使 CRC 與 G474 一致）；`store.abort(…, rolled_back=True)`。
   - 回滾也失敗、或 link 已斷：`pending` 保留並以 `state="unknown"` 重寫一次、`m.hold_enable = "cal_pending: rezero <id> outcome unknown (…)"`，**不 abort**。
   - 最後 re-raise。docstring（`:63`）因此變成真的：「失敗時機器讀起來和原來一樣」。
4. 已知副作用（寫進 docstring 與 `last_abort`）：回滾後 G474 的 `turns` 是 `floor0` 而不是檔案的 `turns`，所以 CRC 與檔案不同，直到下一次 `off` 時的 CONFIG；若 owner 在機器 `stopped` 時重啟，F10 讓它成為「拒絕」而不是「錯框架」。

新增：

```python
def reconcile(machine, store: CalStore, calib: Calib, log=None, wait: float = 1.0) -> Calib
```

先在 `wait` 秒內等第一筆有效 STATUS（`msg is not None` 且 `qok == QOK_ALL`）；等不到：保留 `pending`、設 `hold_enable`、回傳 `calib`。若檔案沒有 `pending`：直接回傳 `calib`。有 `pending` 時依 G474 回報的 `msg.cfg` 分流：

| G474 `msg.cfg` | 動作 |
|---|---|
| ＝檔案的 CRC（`calib.config().crc`） | `abort(why="G474 holds the file's config: ORIGIN never landed or was undone (or the G474 was re-CONFIGed while off)")`，回傳 `calib` |
| ＝ `pending.new.crc` | `machine.adopt(new)`；驗證 `status().q + new.zero` 對 `pending.want`（`pending.legs`）在 `TOLERANCE` 內。通過：`commit(actor="host:reconcile")`、回傳新 `Calib`。不通過：`origin(floor0)` 後 `abort(rolled_back=True)`；該 ORIGIN 失敗則設 `hold_enable` |
| 其他（reset、或 `off` 時被 CONFIG 重新初始化） | `abort(why="G474 reset: file authoritative")` |

每個分支都 `log.add("cal_reconcile", …)`。

### 7.6 `host/served/realsession.py`（269 → ≈278 行）

`Session.open`（`:59-88`）：在 `machsel.open_machine(…)`（`:74`）之後、`cls(…)`（`:78`）之前：

```python
store = CalStore(calib_path, geom=calsign.geom_of(rig_of()) if spec.kind == "real" else None)
calib = rezero.reconcile(machine, store, calib, log)
```

另：`machsel.gate(spec, calib_path, rig=rig_of() if spec.kind == "real" else None)`（`:67`）；`s.geom = <同上的 geom>`（rezero 蓋章用）；`log.add("calibration", rev=calib.rev, code=calib.gate.get("code"), warnings=…)`。P1.5 會把同樣資料放進 `hello.machineInfo.calibration`。emu／sim 不做 geom 檢查（R7）。

### 7.7 `host/cal/calcli.py`（新，≈170 行；P3 把同一批函式包成 ws 動詞）

`uv run python -m host.cal.calcli [--path P] [--rig PATH] <cmd>`；rig 直接讀 `space.scene.ASSETS/"rig.json"`（只 import `ASSETS` 常數，`space/scene.py:20`，不載入 mujoco）。

| 指令 | 作用 |
|---|---|
| `status` | rev、格式（legacy／store）、verdict code 與訊息、警告、`pending`、`trim_pending`（警告「zero of legs […] 已過期，用真值 re-zero」）、`host_writes`、`geom` 對 rig |
| `history [--sha S]` | 由新到舊列 rev；`--sha` 反查 run header 的 `calibration_sha` 是哪個 rev |
| `diff A B` | 兩個 rev 之間改了哪些頂層 key |
| `restore REV --by NAME --reason R` | 把 rev REV 的內容寫成新 rev（有 `pending` 時拒絕；事後 owner 必須重啟，因為記憶體裡的 `rev` 已過期，下次寫入會 `Conflict`） |
| `signoff --by NAME --basis legmap-step\|operator [--note]` | 寫 `signoff` |
| `restamp --by NAME` | 人工確認後把 `geom` 設成目前的 rig |
| `trim-discard --by NAME` | 清掉 `trim_pending` |
| `adopt --by NAME` | 先印出對最後一個 rev 的 `diff`，再接受外來寫入（寫 rev N+1，actor `adopt`） |
| `bench [-n 200]` | 在**暫存複製**上量 `update()` 的 p50／p99（R1；不碰現行檔） |

每個寫入都要 `--by`，並記入 `write`（含 host、pid）。這支 CLI 與運轉中的 owner 同時執行是安全的（flock＋欄位 guard），而且**永遠不碰序列埠**。

### 7.8 `ident/calfile.py`（211 → ≈230 行）與 `ident/bringup.py`（276 → ≈282 行）

- `CalFile.__init__(path, kind="sim", geom=None)`：`self.store = CalStore(path, geom)`；`self.data = self.store.read() or <現行新文件 :111-112>`；`self.rev = self.data.get("rev", 0)`；kind／steps 檢查（`:113-116`）不變。
- **刪除 `save()`**（`:118-128`）。
- `record(step, out, mode, geom=None)` 變成單一 `store.update(f"bringup:{step}", reason, fn, expect_rev=self.rev, guard=<本次推導出的 host key>)`。`fn(d)` 內：
  1. `snapshot = deepcopy(d)`。
  2. `out.ok` 時合併 `out.sections`；`derive_host(d, out.sections)` **只從這次 outcome 帶來的段落推導**：`leg_map` → `legmap`／`sign`；`homing.turns` → `turns`；`zero` → `zero`。這修掉 B3。
  3. 驗證不過則還原 `snapshot` 並加上失敗的 check（行為同 `:138-141`）。
  4. `d["seq"] += 1`；`d["steps"][step] = {…同 :143-145…, "rev": d.get("rev", 0) + 1, "input_rev": self.rev}`。
  - 更新後 `self.data = result; self.rev = result["rev"]`。`Conflict` 往外丟；`bringup.run_step`（`:107-131`）捕捉並回 exit 2：「calibration changed by <actor> at rev N since this step read rev M: rerun」。
- `_measured`（`:172-179`）：**刪掉 pop**（`:177-179`），保留 `meta.measured` 的記帳。
- `status(step)`（`:181-192`）加「被取代」規則：`PRODUCES = {"legmap": ("legmap","sign"), "homing": ("turns",), "level": ("zero",), "level-final": ("zero",)}`；若 `step` 產出的某個 key `k` 滿足 `host_writes[k].rev > steps[step].rev` 且 `host_writes[k].actor` **不是** `bringup:*`，則該步驟為 `"stale"`。只有 host 的 actor（例如 rezero）會取代；`level-final` 不會讓 `level` 變 stale（否則 `next_step`（`:194-198`）會迴圈）。
- 新 helper `set_section(key, value, actor_suffix)` 給 `dry_step`（`ident/bringup.py:134-155`，現在直接 `f.save()` 在 `:150`）。
- `bringup.run_step`：`f.record(step, out, ctx.mode, geom=calsign.geom_of(ctx.rig))`（`:129`）。
- `bringup._host_says`（`:76-83`）：回傳訊息帶 verdict code。
- `ident/step_homing.py:92-93`：`next` 文字加上 `uv run python -m host.cal.calcli signoff --by <you> --basis legmap-step`（`legmap --confirm` 之後才可做）。

### 7.9 `host/legs/ops.py`（211 → ≈205 行）、`host/legs/daemon.py`

- `apply_trim`（`:75-105`）：
  - `|new.zero| ≤ MAX_ZERO`（`:91` 同一條判斷，對全部 6 腿取 max）：`s.calib = eng.m.calib = calib.write_host(new, ("zero",), "host:trim", f"trim id{i+1} {d:+g}")`；同一次寫入重新計算 `trim_pending.legs`（仍超出的腿），沒有就刪段。
  - 超出：`store.update("host:trim", …, fn: trim_pending = {zero: [6 個 rad], legs: [超出的腿], at, base_rev}, expect_rev=s.calib.rev, guard=("zero",))`；記憶體 `s.calib = replace(new, rev=r)`（zero 超出範圍，與現行行為相同）。
  - **刪除** `:97-98` 與 `json`、`os`、`time` 三個 import（`:10-12`）。
  - `Conflict`：回 `{"ok": False, "msg": "calibration changed on disk by <actor>: restart the daemon (Release first)"}`；`kind="locked"` 回「calibration busy: retry」。兩者都**不改任何記憶體**（`s.calib`、`eng.zero`、`host.cal`、ramp 都不動）。
  - `eng.zero = z`、`ramp` 等其餘邏輯照舊（`:96`、`:99-104`），但只在寫入成功之後執行。
- `apply_current`（`:108-126`）：`calib.write_host(new, ("current_ma",), "host:current", f"current {cur}")`，取代 `:121`。
- `fold_zero`（`:129-144`）：呼叫不變（`:137`）；rezero 的 commit 會清 `trim_pending`；失敗時 `:138-141` 只記 log，`trim_pending` 留在檔案裡。
- `api`（`:59-63`）`enable` 分支：`begin_enable` 可能因 `hold_enable` 丟 `ValueError`；`daemon.py:111-112` 會接住，但為了回得乾淨，包 `try/except ValueError → {"ok": False, "msg": str(e)}`。
- `host/legs/daemon.py`：在 `session = open_session(...)`（`:194`）之後記一行 log：若檔案有 `trim_pending`，「trim pending since <at> legs […]（未套用；用真值 re-zero，或 `calcli trim-discard`）」。

### 7.10 常數與 sha 的使用者

- `from host.cal.calib import TURN`：`host/cal/rezero.py:29`、`host/emu/rig.py:26`、`host/cal/boardhome.py:43`、`tests/test_g474c_app.py:22`；名字 `TURN` 保留在各自的命名空間（N8）。
- `host/served/realrecord.py:138-141`、`host/legs/run.py:30-36`：`calibration_sha = calstore.sha`（名字保留，`engine.py:23,88`、`realrecord.py:131` 的呼叫端不用改）；移除變成多餘的 `hashlib`、`Path`、`calib` import（`host/served/realrecord.py:18,21,31`；`host/legs/run.py:13,15,19` 要先確認檔內其他地方沒用，否則 ruff F401 會擋）。

### 7.11 `tools/calimport.py`（新，stdlib only）

`uv run python tools/calimport.py --from DIR --into CALPATH [--dry]`：

1. 來源：`DIR/calibration.pre-*.json` 與 `DIR/calibrations/*.json`，依 `st_mtime`、再依檔名排序。
2. 每份：讀位元組、算 sha256、確認內容是 JSON 物件（**不驗證鍵集合**，N4）；用 `calhist.add_import` 逐位元存成 `import-NNN-<mtime>-<檔名>.json.gz`，index 行 `{rev: 0, import_seq, src, mtime, sha256, bytes}`。
3. 冪等：index 已有同 sha 的就跳過。
4. 取 store 的鎖；**不碰現行檔、不碰來源檔**。
5. `--dry`：印表格（序、檔名、mtime、sha8、頂層 key 數、`signed_off`）。

---

## 8. 逐步執行（每步一個 commit，立刻 `git push`）

**每一步共同的合併閘：** `npm run lint`（ruff、tsc、basedpyright、closure-guard 必須回 `0 in it`）、`npm run test:changed`（重的由 `tools/run.sh` 送 felix）、`tests/test_repo_rules.py`（每檔 ≤ 300 行）。指定測試用 `sh tools/run.sh -m 3 1 uv run pytest <檔> -q`。P0 沒有 node 測試改動。新測試一律 pytest。每一步從 `origin/main` 切分支，合併後立刻 push（CLAUDE.md 鐵律 8）。

**動工前檢查點（不是 commit）：**
1. `git status`（應只有 `?? docs/unify-plan/`）、`git fetch && git log -1 origin/main`。
2. `uv run python tools/closure-guard.py` 記下基準（`ok (159 closure files, …, 0 in it)`）。
3. 對將修改的測試檔先跑一次綠燈基準：`sh tools/run.sh -m 3 1 uv run pytest tests/test_calib.py tests/test_rezero.py tests/test_rezero_rest.py tests/test_ident_hostcalib.py tests/test_ident_bringup.py tests/test_real_no_sim_imports.py -q`。

依賴圖：P0.1 → P0.2、P0.3、P0.5；P0.2 → P0.4；P0.3 → P0.5（`commit` 清 `trim_pending`）；P0.6 依賴 P0.4（`gate(rig=)`）；P0.7 依賴 P0.1（`calhist`）。

### P0.1 校準儲存與 host shim（修 B1；B3 的位元組層）

- **新增**：`host/cal/calhist.py`、`host/cal/calstore.py`（7.1）、`tests/test_calstore.py`。
- **修改**：
  - `host/cal/calib.py`：刪 `save` 本體（`:162-176`）、加 `write_host`、`save` 變 shim、加 `Calib.rev`／`Calib.gate`（`gate` 此時為空，`validate` 只設 `rev`）、`load` 加 `encoding="utf-8"`。
  - `host/served/realrecord.py`、`host/legs/run.py`：`calibration_sha = calstore.sha`（7.10）。
  - `tests/test_real_no_sim_imports.py:10`：`MODULES` 加 `host.cal.calstore`、`host.cal.calhist`、`host.cal.calib`、`host.cal.rezero`（N9：`host.legs.daemon` 已涵蓋 `realsession`；若加 `host.served.realsession` 後該測試失敗，就拆成「必須無 sim」與「允許」兩組並寫原因）。
  - `tests/test_calib.py:115-129`：`monkeypatch.setattr(calib.os, "replace", boom)` 改打 `calstore.os.replace`（`calhist`／`calstore` 各自的 `os`，以實際寫現行檔的那個為準）；列表斷言從 `["c.json"]` 變成 `{"c.json", ".c.json.lock", "c.history"}`。
- **測試（`tests/test_calstore.py`，新；多程序測試用 `multiprocessing.get_context("spawn")` 與檔內模組層 worker 函式，避免 macOS／Linux 預設啟動方式不同）**：

  | 測試 | 斷言 |
  |---|---|
  | `test_host_save_keeps_every_bringup_section` | 用 `CalFile.record` 做出含 `can, h5, leg_map, homing, level, zero_cov, servo, latency, camera, ball, rally, validation` 的檔，`calib.save` 寫入新 turns 後，排除 `HOST_KEYS ∪ STORE_KEYS` 的 canonical 位元組前後相同 |
  | `test_actor_cannot_write_keys_it_does_not_own` | `host:trim` 改 `current_ma` → `ValueError` |
  | `test_guarded_conflict_names_the_writer` | 載入（rev 1）→ 第二寫入者改 zero（rev 2）→ `write_host(zero, expect_rev=1)` 丟 `Conflict(kind="rev")` 且訊息有 actor；只 guard `current_ma` 的寫入不衝突 |
  | `test_history_has_one_snapshot_per_rev_and_rev0_adopts_a_legacy_file` | 扁平 felix 形狀檔，寫一次：history 有 rev 0（actor `adopt`、位元組＝原檔）與 rev 1；`snapshot(0)` 等於原 JSON |
  | `test_restore_writes_a_new_rev` | rev 3 時 restore rev 1 → rev 4，內容＝rev 1（STORE_KEYS 除外）；有 `pending` 時拒絕 |
  | `test_flock_serialises_two_writers` | 2 個 spawn 程序各 50 次受 guard 的 `update`（Conflict 時重讀 rev 重試）：最終 `rev == 100`、100 份快照、100 行 index、沒有遺失遞增 |
  | `test_crash_between_snapshot_and_replace_leaves_old_live_file` | 打掉 `os.replace`：現行檔位元組不變、沒有 tmp 殘留；`history()` 丟掉孤兒快照 |
  | `test_foreign_write_detected` | 寫到 rev 3，再用 7 key 扁平 JSON 覆寫（等同舊程式），下一次 `update` 丟 `ForeignWrite` |
  | `test_write_host_creates_file_when_absent` | 檔案不存在：`write_host(calib, ("zero",), …)` 建出完整 host key＋`meta`＋`version` 的檔，`calib.load` 回得來 |
  | `test_unloaded_calib_writes_unguarded_but_logged` | `Calib.rev is None`（如 `IDENTITY`）時不檢查併發，但 `write.actor/reason` 照記 |
  | `test_lock_timeout_raises_locked_fast` | 另一個程序持鎖時，`lock_timeout=0.05` 在 < 0.2 s 內丟 `Conflict(kind="locked")` |
  | `test_read_and_construct_create_nothing` | `CalStore(p)`、`read()` 之後目錄內沒有鎖檔也沒有 history 目錄（N10） |
  | `test_sha_matches_both_legacy_implementations` | 與 `hashlib.sha256(p.read_bytes()).hexdigest()` 相同；檔案不在 → `None` |
  | `test_old_validate_loads_a_store_written_file` | `calib.validate(json.loads(...))` 對含 `rev/write/host_writes/geom` 的檔通過 |
- **驗收**：上列全綠；`calib.validate` 讀得動 store 寫的檔；closure-guard `0 in it`；`wc -l host/cal/calstore.py host/cal/calhist.py` 各 ≤ 250；`grep -n "os.replace" host/cal/calib.py` 為空。
- **commit**：`calib: CalStore — one writer, read-modify-write, flock, rev, gzip history (host.cal.calib.save is a shim)`。
- **回退**：`git revert`。store 寫出的檔舊程式讀得動（未知 key 被忽略）；history 目錄無害（但回退後若舊程式又覆寫現行檔，之後若再升級就會觸發 `ForeignWrite`，由 `calcli adopt` 處理）。

### P0.2 `CalFile` 改當 store 的客戶端（修 B3）

- **修改**：`ident/calfile.py`、`ident/bringup.py`（7.8）。
- **測試**（`tests/test_ident_hostcalib.py`，105 → ≈170 行；超過就拆 `tests/test_ident_calstore.py`）：

  | 測試 | 斷言 |
  |---|---|
  | `test_record_does_not_revert_rezero_turns` | record homing（turns T）→ `write_host` 以 `host:rezero` 寫 turns T′ → record servo：檔案 turns 仍是 T′ |
  | `test_dependent_steps_stale_after_rezero` | 該 rezero 後 `status("homing") == "stale"`、`level` 仍 `done`；rezero 寫 zero 後 `level`、`level-final` 為 stale；`level-final` 不使 `level` 變 stale；`next_step()` 不迴圈 |
  | `test_record_conflicts_on_concurrent_host_write` | 開 `CalFile` → `host:trim` 寫 zero → record `level`（帶 zero）→ `Conflict` |
  | `test_dry_step_goes_through_the_store` | `servo_dry` 出現、`rev` 增加、history 多一份 |
  | `test_a_failed_gate_still_records_a_failure_and_no_sections` | 現有行為（`tests/test_ident_hostcalib.py:44-51`）在 store 路徑下不變 |

  `tests/test_ident_bringup.py` 不改、必須維持綠燈（`:34-46` 的 stale／kind 測試仍適用）。
- **驗收**：全綠；`grep -n "def save" ident/calfile.py` 為空；`tests/test_ident_hostcalib.py:89-90`（`ctx.cal.data[...]; ctx.cal.save()`）改用 `CalStore(f).update("host:save", …)` 編輯 `meta`（P0.4 再換成真正的 signoff）；`tests/test_ident_hostcalib.py:97-98` 對 `f.data` 的直接改寫保留（只改記憶體，不依賴 `save`）。
- **commit**：`ident.calfile: record through CalStore; derive host fields only from the new sections; host rezero supersedes homing/level`。
- **回退**：`git revert`。

### P0.3 rezero journal、回滾與 reconcile（修 B4）

Q1 已查證（F9–F11），本步不用再等任何調查。

- **修改**：`host/cal/rezero.py`、`host/served/realmachine.py`、`host/served/realsession.py`（7.4–7.6）；`host/cal/calstore.py` 的 `begin`／`commit`／`abort` 若 P0.1 沒帶就在此補。
- **測試**：

  | 測試 | 斷言 |
  |---|---|
  | `tests/test_rezero.py::test_failed_rezero_rolls_back_origin`（emu） | monkeypatch `rezero.plan` 回傳 zero +2° 的 `new`：3 輪後 `ValueError`；該腿 `status().q` 與 `q0` 差 < 1e-6 rad；檔案 host key 逐位元不變；`last_abort.rolled_back is True`；沒有 `pending`；`machine.msg.cfg == machine.expect`；`session.calib` 不變（含 zero） |
  | `tests/test_rezero.py::test_conflict_before_origin_moves_nothing`（emu） | 載入後有另一個 `host:trim` 寫 zero：`Conflict`；`m.origin` 從未被呼叫（spy）；q 不變 |
  | `tests/test_rezero.py::test_rezero_on_an_absent_file_bootstraps_it`（emu；N2） | 檔案不存在：成功後 `C.load(path).rev == 2`，host key 等於 `session.calib` |
  | 既有 `test_rezero_while_off_and_stopped_moves_nothing_and_saves_the_calibration`（`tests/test_rezero.py:45`） | 另外斷言 `C.load(path).rev == 2`、history 有 2 份新的 |
  | `tests/test_rezero_reconcile.py`（新，pure，假 machine 具 `msg.cfg`、`status`、`adopt`、`origin`） | 4 個分支各一個：檔案 CRC → aborted；新 CRC 且讀值對 → committed、回傳 `Calib.rev` 增加；新 CRC 且讀值錯 → `origin(floor0)` 且 aborted；其他 CRC → aborted。回滾 ORIGIN 失敗 → `hold_enable` 被設、`pending.state == "unknown"` |
  | `tests/test_rezero_reconcile.py::test_hold_enable_refuses_enable` | `RealMachine.power("enable")` 在 `hold_enable` 設定時丟以 `enable: cal_pending` 開頭的 `ValueError`（用 `tests/fake_g474.py` 的 scripted G474，stub pipe 用 `tests/linkkit.py`（原寫 `tests/linkkit` 目錄不存在已更正），沿用 `tests/test_rezero_rest.py` 的假物件風格） |
  | `tests/test_rezero_reconcile.py::test_reconcile_waits_for_a_valid_status_then_holds` | 假 machine 一直 `msg is None`：`wait` 後回傳 `calib`、`hold_enable` 被設、`pending` 保留 |
  | `tests/test_rezero_reconcile.py::test_a_second_round_updates_the_same_pending` | 同一 `op_id` 的第 2 輪 `begin` 原地更新 `round`，不丟 `Conflict(kind="journal")` |
  | `tests/test_rezero_reconcile.py::test_commit_clears_trim_pending_for_the_folded_legs` | commit 後 `trim_pending.legs` 少了該些腿；全清則整段消失 |
- **驗收**：emu 上注入失敗：3 次中 3 次 q 回到 `q0` 1e-6 rad 內；第 1 輪即成功的 rezero 恰好 2 次 store 寫入（每多一輪＋1）；`wc -l host/cal/rezero.py` ≤ 300。
- **commit**：`rezero: journal (begin/commit/abort), ORIGIN rollback on failure, reconcile at open, hold_enable`。
- **回退**：`git revert`。殘留的 `pending` 段舊程式不理它；新程式在下次開機 reconcile。

### P0.4 sign-off 閘（修 B2）

- **新增**：`host/calsign.py`（7.2）、`host/cal/calcli.py`（7.7，除 `restamp`；`restamp` 在 P0.6 補）、`tests/test_calsign.py`。
- **修改**：
  - `host/cal/calib.py`：`validate` 設 `gate`、`require_signed` 用 `gate`（7.3），並更新 docstring（`:13`、`:24`、`:132`）與 `host/machsel.py:10`、`ident/live.py:6` 的註解。
  - `ident/calfile.py`：刪除 `_measured` 的 pop（`:177-179`）及註解（`:173-174`）——**此 commit 結束前必須刪除**（P0.2 若已順手刪就不用）。
  - `ident/step_homing.py:92-93`：`next` 文字（7.8）。
  - `ident/bringup.py:_host_says`（`:76-83`）：印 verdict code。
  - `docs/bringup.md:26`、`:127`、`docs/architecture.md:255`、`docs/entrypoints.md`：改寫規則並加 `host.cal.calcli` 一行；`docs/bringup.md` 加規則「agent 不得執行 `calcli signoff`，除非使用者在對話裡明說」（R5）。
- **測試**（`tests/test_calsign.py` 新；`tests/test_calib.py`、`tests/test_ident_hostcalib.py` 改寫）：

  | 測試 | 斷言 |
  |---|---|
  | `test_unconfirmed_legmap_refused_on_real` | 記錄未 `--confirm` 的 legmap，再記 homing、level：`machsel.gate(real)` 丟 `unconfirmed_legmap`；`signoff(basis="legmap-step")` 本身被拒 |
  | `test_legmap_change_voids_signoff` | 簽核後再記錄另一個排列的 legmap：`stale_signoff` |
  | `test_zero_turns_current_changes_keep_signoff` | 簽核後的 `host:trim`、`host:rezero`、`host:current` 寫入：仍是 `signed` |
  | `test_legacy_signed_flat_file_still_opens` | felix 現行檔形狀的 fixture（F15：turns `[0,-1,-1,-1,0,-1]`、sign 全 +1、`meta.signed_off:true, measured:false`、note 文字、zero 四捨五入）：gate 通過、`code == "legacy_signed"`、1 則警告 |
  | `test_legacy_flat_file_without_signed_off_is_refused` | DV5 收緊：非 identity 的扁平檔、`meta` 沒有 `signed_off` → 拒絕，訊息指出要設的 key |
  | `test_empty_steps_counts_as_legacy` | `steps: {}` 且 `meta.signed_off: true`（`tests/test_ident_hostcalib.py:83` 的形狀）→ `legacy_signed`（N6） |
  | `test_operator_basis_only_without_legmap_section` | 有 `leg_map` 段時 `basis="operator"` → `unconfirmed_legmap` |
  | `test_signoff_needs_by_and_no_pending` | 空 `by`、有 `pending` 都被拒 |
  | `test_meta_signed_off_is_ignored_in_store_format` | store 格式下 `meta.signed_off: true` 不放行，並有警告 |

  改寫：
  - `tests/test_calib.py:108-111`（measured 檔不需 sign-off）→ 反過來：GOOD 無 `signed_off` 被拒（`match="signed_off"`）。
  - `tests/test_calib.py:75-83`（`test_the_gate_lets_a_valid_calibration…`）與 `tests/test_calib.py:9-10` 的 `GOOD` fixture（原寫 `:61-72` 已更正：那段是 gate 拒絕測試，沒有 fixture）：`GOOD` 的 `meta` 加 `"signed_off": True`（只在 gate 測試裡加，`validate`／round-trip 測試不需要）。
  - `tests/test_ident_hostcalib.py:95-105` 改名 `test_measured_fields_need_an_explicit_signoff_bound_to_the_wiring`：四欄測滿後 `meta` 的 `placeholder`／`signed_off` **不再被刪**；`require_signed` 仍拒，直到 `calsign.signoff(...)`。
  - `tests/test_ident_hostcalib.py:89-92`：改用 `CalStore(f).update("cal:signoff", …)` 或 `calsign.signoff(basis="operator")`。
- **驗收**：felix 形狀的檔能開 `real:`（只過 gate：`real:/dev/null`，如既有測試做法）；未確認的 legmap 被拒；`grep -rn 'pop("signed_off"' host ident` 為零。
- **commit**：`calib: explicit sign-off record bound to (legmap, sign); legacy flat files need meta.signed_off; host.cal.calcli`。
- **回退**：`git revert`。`signoff` 記錄舊閘看不見、無害。

### P0.5 trim 一律存檔（修 B5，刪孤兒）

- **修改**：`host/legs/ops.py`、`host/legs/daemon.py`（7.9）。
- **測試**（`tests/test_legs_calstore.py` 新，pure，用 `SimpleNamespace` 假 engine：`m.status`、`s.calib`、`s.runner.lock`、`s.host`、`zero`、`ramp`、`c`、`clock`、`log`、`runs_dir`）：

  | 測試 | 斷言 |
  |---|---|
  | `test_trim_within_max_zero_saves_zero_only` | 只有 `zero`、`write`、`host_writes.zero` 變 |
  | `test_trim_beyond_max_zero_persisted_pending` | 檔案有 `trim_pending.zero[i] > 0.2` rad；重載後同值；`runs_dir` 內沒有 `zero-unbounded.json` |
  | `test_trim_back_within_limit_removes_the_pending_leg` | 超出後再 trim 回範圍：`trim_pending` 消失、`zero` 被寫入 |
  | `test_fold_commit_clears_trim_pending` | 假 rezero commit |
  | `test_apply_current_keeps_sections` | bring-up 文件上 `apply_current`：非 host key 逐位元不變 |
  | `test_trim_conflict_leaves_memory_unchanged` | `s.calib`、`eng.zero`、`host.cal`、`eng.ramp` 全不動 |
  | `test_trim_lock_busy_returns_retry_message` | `kind="locked"` → `{"ok": False}` 且訊息含 `busy` |
  | `test_failed_fold_does_not_loop` | `fold_zero` 失敗後不再每個 tick 重試（`do_stop` 已清 `c`），檔案只多一組 begin／abort |

  `tests/test_legs_emu.py`（檔頭 `pytestmark = pytest.mark.slow`：`:21`）不在合併閘；在 felix 用 `sh tools/run.sh -m 3 1 uv run pytest tests/test_legs_emu.py -q -m slow` 手動跑一次（`:107` 的 `zero all 16` 與 `:122` 的 `calibration_sha` 斷言都要仍通過）。
- **驗收**：每次 trim 後「記憶體 zero ＝ 檔案 zero，或檔案的 `trim_pending.zero`」；`grep -rn zero-unbounded host` 為零；`wc -l host/legs/ops.py` ≤ 300。
- **commit**：`legs.ops: trim and current go through CalStore; beyond-MAX_ZERO trims persist as trim_pending; drop zero-unbounded.json`。
- **回退**：`git revert`。

### P0.6 單一 TURN 與幾何戳記

- **修改**：`host/cal/calib.py`（`RATIO`／`TURN` 已在 7.3）；4 個 importer（7.10）；`host/calsign.py`（`geom_of`、`check_geom`）；`host/machsel.py`（`gate(rig=…)`）；`host/served/realsession.py`（傳 rig，7.6）；`ident/calfile.py`、`ident/bringup.py`（傳 `geom`）；`host/cal/calcli.py`（`restamp`）。
- **測試**：

  | 測試 | 斷言 |
  |---|---|
  | `tests/test_calib.py::test_turn_single_source` | `calib.TURN == 2π / rig["gearbox"]["ratio"]`；AST 掃 `host`、`ident`、`vision`、`tests`，頂層指派 `TURN =` 恰一筆 |
  | `tests/test_calsign.py::test_geom_mismatch_refused` | 以 crank_len 108.6 蓋過戳的檔、用 68.8 的 rig 過 gate → `MachineRefused`，訊息同時含兩個長度；位移 0.05 mm 通過 |
  | `tests/test_calsign.py::test_missing_stamp_warns` | 無 `geom` → 警告不拒絕 |
  | `tests/test_calsign.py::test_rezero_stamps_geom` | rezero／trim 寫入後 `geom` 存在且等於 `geom_of(rig)` |
  | `tests/test_calsign.py::test_geom_detects_crank_rest_deg` | `lower` 改變（`crank_rest_deg` 不同、`crank_len` 相同）也被抓到（`lower` 在 `geom` 內，F18） |
- **驗收**：`grep -rn "^TURN *=" host ident vision tests` 恰一筆；oscar 過期 rig（68.8）對 felix 蓋章的檔（108.6）被拒——這是真實情境（F18）。`tests/test_rezero.py:11`、`tests/test_rezero_rest.py:12`、`host/cal/boardcal.py:158,234` 仍通過（N8）。
- **commit**：`calib: single TURN/RATIO; geometry stamp (crank_len, pivot, lower) checked at the real-machine gate`。
- **回退**：`git revert`。

### P0.7 felix 歷史匯入

- **新增**：`tools/calimport.py`（7.11）、`tests/test_calimport.py`。
- **測試**：
  - `test_import_preserves_bytes_and_order`：5 個 tmp 檔設定 mtime；解壓後位元組＝原檔；`import_seq` 依 mtime；來源檔 mtime 與大小不變。
  - `test_import_is_idempotent`。
  - `test_dry_writes_nothing`（目錄無任何新檔）。
  - `test_import_does_not_validate_key_sets`（缺 `current_ma` 的檔照存，N4）。
  - `test_import_takes_the_store_lock`。
- **felix 執行**：
  - 合併後任何時候可做唯讀 dry run：`felix 'cd ~/project/max-physical-lab/stewart-platform-2-0 && git pull --ff-only && uv run python tools/calimport.py --from ~/tmp/sp2 --into ~/tmp/sp2/calibration.current.json --dry'`，預期 17 列（F16）。**注意**：這會在 felix 主 checkout 做 `git pull`——它是使用者的 checkout，P0 的 agent 不自己做；列為使用者在場步驟 S1（第 13 節）。
  - 真匯入在 P1.10 或 P4.2，`--into` 指向新 owner 的檔（`~/sp2-state/calibration.json`，P4.2 延期則 `~/tmp/sp2/calibration.current.json`）。
- **驗收**：17 筆、sha256 逐筆相符、來源檔 `stat` 前後相同。
- **commit**：`tools/calimport.py: import hand-made calibration snapshots as history (bytes verbatim, idempotent)`。
- **回退**：刪除 import 檔與其 index 行。

### P0.8 轉圈連續性檢查（2026-11-28 新增；規格由 turn-continuity session 提供，韌體側在 branch `worktree-turn-continuity-fix` 7a912f84／e296dc03，未合 main）

- **根因**（log 實證，14:44:43／14:50:06 兩次重現）：A. 驅動器斷電重啟後 0x31 歸零，G474 的 `q = c + 0x31` 悄悄回到上次 Enable 的姿態，qok 仍 0x3F（腿 3、5 差 −4.76／−4.28°）；B. 開機 turns 取 CONFIG 固定視窗，離 landing 姿態 reset 會整圈翻（F9）。韌體修 A 路徑（`fw_q_forget`：no-reply fault 清 qok、reboot 以 `q_ref` 選整圈）；**MCU 重啟會清 `q_ref`**，B 路徑只能靠 host 的 `last_q`。
- **依賴**：P0.3（reconcile、`hold_enable`）、P4.1a（`paths.state_dir()`）、P0.6（單一 `TURN`）。
- **新增 `host/safety/continuity.py`**（≤120 行、stdlib＋math、不在 closure）：`classify(last_q, q, turn) -> list[Verdict]` 逐腿 Δ＝q−last_q、k＝round(Δ/turn)、r＝Δ−k·turn：非有限 → `no_data`；|r| > 0.25·turn（5.625°）→ `ambiguous`（含 k＝0）；否則 k＝0 → `ok`、k≠0 → `flipped(k)`（建議真值 q − k·turn）。0.25 圈是保守帶：0.25–0.5 圈兩個候選整圈幾乎等距，選錯＝平台 22.5° 偏差。**只 hold 不自動修**（零點寫入是不可逆類；P3 視覺一致才可自動）。
- **狀態檔 `paths.state_dir()/last_pose.json`**（不進 CalStore）：`{"v":1,"t":<utc>,"seq":n,"frame":{"sign":[6],"turns":[6],"cal_rev":int|null},"q_rad":[6]}`，q 是 STATUS 的 G474 座標（含整圈）；`frame` 用 sign＋turns 而非 `cfg_crc`（crc 含 current_ma，trim 電流會誤作廢）。owner 唯一寫入，`tmp → fsync → os.replace`。**寫入條件全部成立**：link 上、`qok == ALL`、讀齡 ≤ 0.25 s、q 全有限、狀態非 fault；**永不從 fault／silence 寫**。週期：變化 ≥ 0.05° 且距上次 ≥ 2 s（≤ 0.5 Hz），在 housekeeping 執行緒（不在控制 tick）；另在乾淨 stop／off 轉換、以及每次 rezero／`calrun.zero.apply` commit 的**同一事務**寫（turns 變了 frame 同步，否則 rezero 後自判不連續）。
- **檢查**（P0.3 reconcile 之後、允許 enable 之前）：檔案 OK 且 frame 符合當前 sign／turns → classify；任一腿 `flipped`／`ambiguous` → `hold_enable = "cal_pending: continuity leg i k=… Δ=…°"`，enable 拒絕 code `continuity`，唯一出口 `calrun.zero.apply`（P0 期間＝`rezero(keep_fraction)`）。**無 last_q**（不存在／不可解析／frame 不符）＝`unknown` → **fail closed**：`hold_enable = "cal_pending: no last_q — confirm landing"`，由第一次成功的 rezero／`calrun.zero.apply` 播種；**不自動播種**（會把已錯的標號固化）。felix 部署後第一次開機屬此情況（多一次確認）。手轉曲柄 > 半圈同一出口。
- **測試**（`tests/test_continuity.py` pure；`tests/test_continuity_emu.py` emu＝實機 C 韌體＋plant＋驅動器模型）：
  | 測試 | 斷言 |
  |---|---|
  | `test_classify_table` | Δ ∈ {0, ±0.2, ±1, ±1.2, ±2, 0.3, 0.5 turn, NaN} 各一列的 verdict |
  | `test_silence_restart_forgets_qok_and_reboot_recovers`（emu） | 靜音全部驅動器 ≥ 1 s、解除並把 0x31 歸 0：qok＝0、enable／release `qok_bad`；逐腿 `power reboot` 後 q＝真實姿態 ±0.05°、qok＝ALL；期間 `last_pose.json` 的 mtime／seq 不變 |
  | `test_mcu_reset_off_landing_flips_and_zero_apply_fixes`（emu） | 腿 3 真 q≈+1.4° 時 MCU 重啟：STATUS q[3]＝1.4−22.5°，`flipped(k=−1)`，enable 被 `continuity` 擋；rezero(keep_fraction) 後 q[3]＝+1.4°、turns[3]＋1、`last_pose.json` 與校準同一事務更新、enable 通過 |
  | `test_ambiguous_holds_without_suggestion` | Δ＝0.4·turn 與 1.4·turn 都 hold、不給修正建議 |
  | `test_no_last_q_fails_closed_then_seeds` | 無檔 hold；播種後同情境通過；out-of-band 改 turns（frame 不符）＝無檔 |
  | `test_write_discipline` | qok≠ALL／NaN／讀齡 > 0.25 s／fault 不寫；`os.replace` 前 crash 舊檔可讀；寫頻 ≤ 0.5 Hz |
- **commit**：`continuity: last_pose.json + classify; hold enable on a whole-turn jump or missing reference`。**回退**：`git revert`（`last_pose.json` 無害）。
- **後續 spike（不擋本卡，排在 P0 之後由使用者決定）**：CONFIG 攜帶逐腿 `q_ref`，韌體開機直接以連續性選整圈＝B 類缺陷的單一機制解（host 檢查只剩驗證）；代價 wire 協定加欄（`wire.py`／`wiremsg.py` 與 C 側 `fw_wire`／CRC 同改、協定版本升）、重燒。

---

## 9. 與設計稿的差異（以程式碼為準）

### 9.1 設計稿對 02-architecture 的修正（DV1–DV8，原樣保留，本章照做）

| # | 02-architecture 寫 | P0 做 | 理由 |
|---|---|---|---|
| DV1 | sign-off 雜湊涵蓋 `(legmap, sign, turns)` | 只涵蓋 `(legmap, sign)`；`turns` 只記進 `signoff.turns_at` 供稽核 | `engine.py:198-200` → `ops.fold_zero` → `rezero` 會在 trim 超過 0.2 rad 後自動改 `turns`；含 turns 的雜湊會讓每次 fold 都作廢 sign-off，下次 owner 啟動就拒絕機器 |
| DV2 | 每次寫入前快照**舊**檔 | 每個 rev 存**新**內容；寫前的舊檔在第一次 store 寫入時以 rev 0（actor `adopt`）收下 | 涵蓋相同，`restore(N)`／`diff(a,b)` 變成直接讀取；gzip 控制成長 |
| DV3 | calimport 匯入成「rev 0..n」 | 匯入檔是 `rev: 0, import_seq: n`，不當 live rev | `rev` 只代表「store 寫過的狀態」 |
| DV4 | `meta.rig_sha`／`crank_mm` 對 `cad/hardware.json` 比對 | store 自己的頂層 `geom`（`ratio, crank_len_mm[6], pivot, lower, rig_sha`）對 `rig.json` 數值比對 | 鐵律 7（幾何數字只取自 `rig.json`）；host 不能 import `twin/crank`（F18）；`lower` 帶著 `crank_rest_deg` |
| DV5 | 舊扁平檔「照樣能開，帶警告」 | 必須 `meta.signed_off is True` 才能開 | 今天非 identity 的扁平檔不需 `signed_off` 就過（F7）；felix 現行檔與 17 份快照都有（F15、F16）；`tests/test_calib.py:108-111` 刻意反轉 |
| DV6 | `trim_pending{zero_deg, at}` | `trim_pending{zero（crank rad）, at, base_rev, legs}`，**重啟時不自動套用** | 單位與 `zero` 一致；自動套用會跑 `fold_zero`，而它結尾是 `begin_enable`（`ops.py:144`）：機器會自己 enable |
| DV7 | 啟用前要操作者下 `cal.reconcile` 動詞 | owner 開機時**自動** reconcile，依 G474 回報的 CRC 決定；只有回滾 ORIGIN 本身失敗才 `hold_enable` | F9／F10 讓每個分支都可由 `msg.cfg` 判定，ORIGIN 不移動任何東西，不需要人決定 |
| DV8 | bring-up `--real` 寫 staging revision | 不做 staging；sign-off 就是晉升閘 | 新接線在現行檔未簽核 → 下次開機（雜湊變了）被拒；第二個檔會重新製造這次要消除的重複 |

### 9.2 本章在讀碼後額外補強或釐清的地方（設計稿沒寫或與碼有出入）

| # | 內容 | 依據 |
|---|---|---|
| 9.2.1 | **檔案不存在的 bootstrap**：`update(create=True)`、`begin(seed=…)`、`write_host` 在檔案不存在時寫完整 host key＋`meta`＋`version`；此時 actor 子集檢查放寬 | 設計稿的 `fn` 只複製 `keys`、且部分文件只准 `bringup:*`；但 `tests/test_rezero.py:45-61`、`tests/test_legs_emu.py:66,107` 都從不存在的檔案開始（N2），不補會讓既有測試失敗 |
| 9.2.2 | **tick 執行緒的鎖等待**：`lock_timeout`，ops 用 0.05 s，逾時回「busy: retry」；`Conflict.kind` 分 `rev／locked／foreign／journal` | N3；設計稿只在 R1 談 `F_FULLFSYNC` 延遲，沒談 10 s 輪詢鎖會讓控制迴圈停過 G474 的 250 ms 靜默門檻 |
| 9.2.3 | **多輪 `begin`**：同一個 `op_id` 的第 2、3 輪原地更新 `pending`；成功路徑「恰好 2 次寫入」只在第 1 輪成功時成立，每多一輪＋1 | `host/cal/rezero.py:82` 迴圈；設計稿的驗收寫成「恰好 2 次」 |
| 9.2.4 | **`legacy` 的定義**把 `steps: {}`（空）也算沒有 steps | `tests/test_ident_hostcalib.py:83` 的 fixture（N6）；否則該測試必須整個重寫 |
| 9.2.5 | **拆 `calhist.py`** | 估 `calstore.py` 會逼近 300 行（見 7.1） |
| 9.2.6 | **`calimport` 不驗證鍵集合** | 17 份快照中 12 份缺 `current_ma`（N4） |
| 9.2.7 | **`CalStore` 讀／建構不得建立任何檔案** | `ident/apply.py:60`、`ident/dryrun.py:204` 唯讀開 `CalFile`（N10） |
| 9.2.8 | **`calcli bench`** 在暫存複製上量 `update()`；設計稿 R1 提到卻沒列進 CLI 表 | R1 |
| 9.2.9 | 舊測試 `tests/test_calib.py:115-129` 的列表斷言與 `calib.os.replace` 打法必須跟著改 | 該測試現況（鎖檔與 history 目錄會出現在 tmp 目錄） |
| 9.2.10 | `test_real_no_sim_imports.py` 的 `host.legs.daemon` 已涵蓋 realsession 鏈 | N9；設計稿「若 realsession 拖 mujoco 就拆清單」在現況不會發生 |

### 9.3 與設計稿一致、已複查無誤的關鍵斷言

F1–F19 逐條複查結果見 5.1，沒有發現與碼矛盾之處；唯一的數字細節差異：設計稿 F4 寫 `ident/calfile.py:111-128`，實際 `CalFile.__init__` 從 `:109` 起（不影響結論）。

### 9.4 行為改變（要讓使用者知道）

- bring-up 的 `can --real --machine real:<dev>` 在「檔案已經記錄過任何步驟」之後，需要先有 `signoff`（`calcli signoff --basis operator`），否則 `machsel.gate` 拒絕（N5：`ident/live.py:27`）。檔案還是「空 steps 的舊扁平＋`meta.signed_off`」時不受影響。拒絕訊息會直接印出要下的指令。這是 DV5／DV8 的直接後果，不是副作用。
- `calibration.json` 的位元組表示改變（`sort_keys`、結尾換行、`ensure_ascii=False`）：只影響 `calibration_sha` 的**值**（每次內容變動本來就會變），不影響其意義。

---

## 10. 資料遷移

| 資料 | 動作 |
|---|---|
| felix `~/tmp/sp2/calibration.current.json`（F15，扁平） | 維持原樣。新 owner（P1.10）第一次 store 寫入時，原位元組先寫成 history rev 0（`adopt`），再寫 rev 1。它以 `legacy_signed` 開機；完成 U5（sign 實測）並 `calcli signoff` 後升為 `signed` |
| felix 17 份快照（F16） | P0.7 匯入；刪除原檔是 U9（要先歸檔冷藏碟） |
| oscar `design/out/calibration.json`（placeholder） | 不碰；仍被拒（placeholder 且無 sign-off） |
| felix `runs/zero-unbounded.json` 既有檔 | 沒有讀者；隨 U9 歸檔 |
| run header 的 `calibration_sha` | 意義不變；store 時代的檔案用 `calcli history --sha` 反查 rev |
| `design/out/bringup/sim/calibration.json`（sim 的 bring-up 檔） | 同樣由 store 寫（`kind: sim`）；`geom` 為 `None`（不蓋章），旁邊會長出 `calibration.history/`（`design/out/` 已 gitignore） |

---

## 11. 驗證路徑：先 emu，再實機閘

### 11.1 emu（無硬體，全部在 felix lane）

1. `sh tools/run.sh -m 3 1 uv run pytest tests/test_calstore.py tests/test_calsign.py tests/test_rezero.py tests/test_rezero_reconcile.py tests/test_legs_calstore.py tests/test_calimport.py tests/test_ident_hostcalib.py tests/test_ident_bringup.py tests/test_calib.py -q`。
2. `sh tools/run.sh -m 3 1 uv run pytest tests/test_legs_emu.py -q -m slow`（legs daemon 在 emu 上，trim／current／zero 都經 store）。
3. 手動 emu 浸泡：`host.legs.daemon --machine emu`，`SP2_CALIBRATION` 指向 felix 形狀 fixture 的暫存複製；做 20 次 trim（10 次超出 MAX_ZERO，逼出 fold）、5 次 `lg zero`、2 次 `current`。預期：`rev` 恰好增加寫入次數；所有非 host key 逐位元穩定；最後檔案 zero ＝ engine zero；`history` 份數＝寫入次數＋1（rev 0）。
4. `calcli bench -n 200`（R1）：在 felix 量 `update()` p99，目標 ≤ 40 ms（遠低於 G474 的 250 ms 靜默停機）。超標則改為寫入執行緒（並以 `trim_pending` 維持「記憶體＝檔案」語意）。

### 11.2 實機閘（全部在 P1.10 或之後；P0 本身不碰硬體）

見第 13 節。

---

## 12. 與其他工作流的介面

| 工作流 | 介面 |
|---|---|
| P1.1 powerrules | 吸收 `RealMachine.hold_enable`，verdict code `cal_pending` |
| P1.5 | `hello.machineInfo.calibration = {rev, code, legacy, warnings, pending, trim_pending}`（讀 `Calib.gate` 與 store） |
| P1.7／P1.8 | trim／current 搬到 `host/crankrig/`，保留 `write_host` 呼叫，之後刪 daemon ops |
| P1.10 | 跑閘 H0–H3 與 P0.7 真匯入 |
| P3.4 | boardcal 以 `vision:*` actor 寫 `lens`、`board`（加進 `ACTOR_KEYS`）；`calrun.zero.apply` 呼叫 `rezero.rezero`，所以 journal 也保護視覺 zero |
| P3.5 | `calcli` 函式包成 ws 動詞（列在 12 §3.5）：`cal.status／history／diff`（免租約）、`calrun.signoff／restore／restamp／trim.discard`（租約；signoff 只准人類頁，U3） |
| P4.1 | `calib.default_path()` 經 `host/paths.py` 解析；history 隨路徑 |
| P4.2 | 部署閘在 `pending` 存在時也拒絕 |
| P4.4 | 在鎖內複製現行檔＋history 並驗 sha256 |
| P5 | `Applied` 經 `CalFile` 讀，所以 stale／superseded 語意適用 |

### sign-off 的使用者介面（P3 的選擇；P0 的資料同時支援三種）

1. **A. 接線表勾選＋輸入確認**：顯示「位址 → 腿 → sign」、與上次 sign-off 的差異，要求輸入腿數；快，但靠人仔細看。
2. **B. 兩段式按鈕＋實體抽查**：對每個位址以 2°/s 微動 1°（使用者在場、機器 enable），viewer 標出預測的腿，使用者按「動的和圖一致／不一致」；6/6 通過才寫 sign-off。證據最強，但需要 P5 的 move 動詞。
3. **C. 只有 CLI**（P0 現況）＋ playground 唯讀狀態徽章。

建議：P3 先做 A，等 move 動詞存在後把 B 加成 A 之前的可選「驗證」步驟；兩者寫同一種 `signoff{basis}` 記錄。

### 已替你決定（每項一句理由）

- 欄位層級樂觀併發而非整檔：sign-off 夾在兩次 trim 中間不該造成假衝突。
- rezero commit 逐腿合併：絕不碰其他腿的 zero。
- 快照用 gzip：不刪除也能控制成長（刪除不可逆）。
- reconcile 自動：每個分支都可由 G474 的 CRC 判定，ORIGIN 不移動任何東西。
- `trim_pending` 不自動套用：自動套用會自動 enable。
- P0 的操作介面是 `calcli`：P3 的動詞重用同一批函式，不做第二套實作。
- bring-up `--real` 不做 staging 檔：sign-off 就是晉升。
- 拆 `calhist.py`：避免 `calstore.py` 貼近 300 行上限。
- tick 執行緒鎖逾時 0.05 s：不為了寫檔讓控制迴圈沉默超過 G474 的 250 ms。
- 仍待使用者決定（P0 沒有新增）：**U5** sign 的實體量測（非舊式 sign-off 的前提）；**U3** 已定（2026-11-28）：sign-off 只由使用者本人——P0 的 `calcli signoff` 要求 `sys.stdin.isatty()` 且手打要簽的 rev（agent 的工具沒有 TTY，拒絕 `signoff_needs_tty`），P3.5 起只留 GUI；**U9** 匯入後刪 felix 原檔。

---

## 13. 風險與回退

### 13.1 風險表

| # | 風險 | 影響 | 緩解 |
|---|---|---|---|
| R1 | `F_FULLFSYNC` 與 gzip 快照在 legs 控制執行緒（tick 之間）造成延遲 | G474 靜默 250 ms 會停機 | 只對現行檔 full fsync、快照用普通 fsync；鎖逾時 0.05 s；`calcli bench` 量 p99（目標 ≤ 40 ms）；超標改寫入執行緒 |
| R2 | 舊程式（felix 的 pid 18708、z-wt）在新程式寫過之後又覆寫現行檔 | 丟 `rev`／`signoff` | H0 規則；`ForeignWrite` 偵測；`calcli adopt` 先印 diff |
| R3 | history 成長：rezero 最多 4 次寫入；bring-up 文件 ~30–100 KB | 磁碟 | gzip 約 10×；不刪除（不可逆）；P4 把 state 目錄備份到冷藏碟 |
| R4 | 回滾後 G474 的 `turns = floor0`，與檔案不同 | CRC 不符 | 框架是對的；CRC 不符本來就是 fail-safe（F10）；下次 `off` 時 CONFIG 才對齊；寫在 docstring 與 `last_abort` |
| R5 | agent 自己簽核（`--by` 是自由文字） | sign-off 失去意義 | `by` 連同 host、pid 記錄；規則寫進 `docs/bringup.md`：agent 除非使用者在對話明說，不得執行 `calcli signoff`；P3 加人類專用的 GUI 按鈕 |
| R6 | DV5 收緊讓某個手寫扁平檔打不開 | 無法啟機 | 只有 felix 的檔在用，且它通過（F15）；拒絕訊息明說要設哪個 key |
| R7 | 過期的 oscar `rig.json`（68.8）造成 geom 拒絕 | oscar 上的 real 工具被擋 | emu／sim 不做 geom 檢查（只 gate `real`）；real 只在 felix 跑 |
| R8 | 第一次 store 寫入會用「當下的 rig」為舊扁平檔蓋 `geom` 章，等於未經人工比對就洗白 | 戳記失去意義 | 蓋章前一定通過 gate 的比對（沒有戳記 → 只是警告）；H1 要人工看 `calcli status` 的 crank_len 是 108.6 |
| R9 | `bring-up can` 需要 operator sign-off（9.4） | 流程多一步 | 拒絕訊息印指令；文件說明 |
| R10 | `Calib.gate`／`rev` 在 `dataclasses.replace` 時被帶到新物件 | 舊 `gate` 被誤用 | `gate` 只在 `load`／`validate` 設；`require_signed` 只在 `machsel.gate` 對剛載入的物件呼叫；測試 `test_replace_keeps_rev_until_store_write` |
| R11 | 多程序測試在 macOS（spawn）與 Linux（fork）行為不同 | flaky | 一律 `get_context("spawn")` ＋ 檔內 worker |
| R12 | basedpyright baseline：新程式碼 `fcntl` 型別、`dict` 動態鍵 | lint 失敗 | 新命中修掉不塞 baseline；誤報才用帶理由的 `# pyright: ignore` |

### 13.2 逐步回退

| 步驟 | 回退方式 | 資料面後果 |
|---|---|---|
| P0.1 | `git revert` | store 寫的檔舊程式讀得動；history 無害 |
| P0.2 | `git revert` | 無 |
| P0.3 | `git revert` | 殘留 `pending` 舊程式忽略；新程式下次 reconcile |
| P0.4 | `git revert` | `signoff` 記錄無害 |
| P0.5 | `git revert` | `trim_pending` 無害 |
| P0.6 | `git revert` | `geom` 無害 |
| P0.7 | 刪除 `import-*.json.gz` 與 index 行 | 無 |

**整體回退原則：** 回退只動程式；不刪 `calibration.history/`、不刪 `rev`／`write` 等 key。若回退後舊程式覆寫過現行檔，再升級時以 `calcli adopt` 處理（先看 diff）。

---

## 14. 需要使用者在場的實機步驟

> P0 本身（P0.1–P0.7 的程式與測試）**完全不碰硬體**。以下全部發生在 P1.10 切換或之後，且要求：驅動器 off 或 stopped、使用者在場、手靠近平台。agent 不上電、不碰序列埠、不替使用者簽核。

| 閘 | 時機 | 做什麼 | 通過條件 | 失敗時 |
|---|---|---|---|---|
| **S1**（felix 唯讀） | P0 合併後 | 使用者允許在 felix 主 checkout `git pull --ff-only`，再跑 `calimport --dry`（唯讀） | 列出 17 列，sha 與 `felix shasum` 相符 | 不影響其他任何事 |
| **H0** | P0 合併後、P1.10 之前 | **不在 felix 現行檔上用新版 `calcli` 寫入、不跑 `ident.bringup --real`**，直到舊 daemon（pid 18708）被停掉 | 舊 daemon 仍是 `z-wt` 的 `004825d7` 且沒有新程式碰過現行檔 | 若已被新程式寫過：用 `calcli adopt` 看 diff 後決定 |
| **H1** | 新 owner 第一次在真機開機 | `calcli status`；比對 history rev 0 的 sha 與切換前現行檔的 `shasum -a 256`（切換前要重算，F15 的雜湊會隨 trim 變）；人工看 `geom.crank_len` 是 108.6 | code 是 `legacy_signed`、無 `pending`、無 `trim_pending`、rev 0 位元組＝切換前檔案 | 不開機；找出差異 |
| **H2** | 第一次真機 rezero | 機器 `stopped`。做一次 `keep_fraction` 的 no-op rezero，truth 取現讀值 | `turns` 不變、rev ＋2、讀值與前一次差 < 0.05°、非 host key 逐位元不變 | 以 `calcli restore` 回上一個 rev，owner 重啟 |
| **H3** | 一條腿、機器 `on` | trim ＋0.5° 再 −0.5° | 檔案 zero 回到起始值 1e-12 內、共 2 個 rev | 同上 |
| **H4** | — | rollback／reconcile **不在實機上做故障注入**；只有 emu 證據 | — | — |
| **H5** | U5（sign 實測）之後 | 使用者親自：`calcli signoff --by <你> --basis operator`（或在 bring-up 的 legmap 加 `--confirm` 後用 `--basis legmap-step`） | code 變 `signed` | 維持 `legacy_signed`，機器照舊能開 |

另外三個仍待使用者決定的事：**U5**（實體量測 sign；felix 檔寫著「sign NOT measured (+1 assumed)」，F15）、**U3**（已定：只由使用者本人，P0 以互動式 TTY 閘）、**U9**（歸檔冷藏碟後才能刪 felix 的原快照）。
