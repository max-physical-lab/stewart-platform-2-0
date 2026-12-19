# ADR-0018　Stewart 主機的即時執行器統一使用 Rust

2026-12-20 採用，見 [#1303](https://github.com/max-physical-lab/stewart-platform-2-0/issues/1303)。

SIM 和 REAL 曾可選不同的執行器。測試可能只驗到 Python 路徑，漏掉部署時的連線和停機行為。
自 `83798236d` 起，兩種主機都由 `sp2-daemon` 排程即時動作並持有 G474 連線。
主機找不到可用的 daemon 就拒絕啟動。退役前的版本保留在 Git 標籤 `retired/python-runner`（`5eb3bfb23`）。

## 維護分工

下表左欄為標籤中的舊模組名。Rust 檔名以 `rtcore/crates/sp2-daemon/src/` 為起點。
舊有量測及事件是否已在新路徑驗證，以[遷移清冊](../parity/rtcore.json)為準。

| 舊模組 | 現在的責任歸屬 |
| --- | --- |
| realrun | `rt_loop.rs` 執行即時迴圈，`host/served/rtrun.py` 同步主機狀態並提交動作。 |
| realmachine | `host/rtclient/machine.py` 的 RtMachine 是主機與 daemon 的介面。 |
| linkio | `serial_port.rs` 存取序列埠，模擬器端仍用 `host/emu/ptyio.py`。 |
| linkcore | `serial_io.rs` 負責連線收發，握手由 `serial_handshake.rs` 處理。 |
| linkrx | daemon 接收裝置回報，RtMachine 將狀態和事件送入主機。 |
| linksup | `serial_io.rs` 監督連線與重連，`stop_owed.rs` 追蹤尚未完成的停止。 |
| turnjump | `rtcore/crates/sp2-core/src/safety/turnjump.rs` 判定整圈跳變，RtMachine 回報計數。 |
| ask | RtMachine 透過 daemon 操作風扇與燈。ESP 命令和更新經 AUX 交給 `host/machine/espaux.py` 和 `host/machine/espota.py`。 |
| mpwr | RtMachine 的 motor_power 經 daemon 操作馬達電源。 |
| linklog | `rawlog.rs` 寫原始紀錄，`host/base/eventlog.py` 的 read_raw 讀取分段資料。 |
| lagwatch | 接收延遲處理的驗證見清冊 lag_give_up 與 lag_flush。 |
| rtt | 往返時間的驗證見清冊 measurement:rtt。 |
| slowwrite | 寫入停頓的驗證見清冊 write_stall、slow_write 與 slow_writes。 |
| targetgap | 指令間隔的驗證見清冊 measurement:target_gap。 |

Python 繼續負責規劃、視覺、操作介面、模擬器與通訊格式。離線研究用執行器另見
[#1298](https://github.com/max-physical-lab/stewart-platform-2-0/issues/1298)。

## 如何驗證

在新工作樹完成 `npm run bootstrap` 後，從該目錄依序執行下列指令。

```sh
jobdesk test tests/test_python_runner_retired.py
jobdesk parity-proof --full
jq -r '.items[] | select(.status=="open") | [.key,.safety,.issue] | @tsv' docs/parity/rtcore.json
```

第一項檢查舊切換開關和匯入是否重現。第二項重跑已對映的測試，即使目前沒有程式差異也會執行。
最後一項列出未證明的行為、安全標記與追蹤編號。`retired` 表示舊路徑已移除，仍須追蹤
[#1561](https://github.com/max-physical-lab/stewart-platform-2-0/issues/1561) 的驗證缺口。
這些檢查不包含實機驗收。
