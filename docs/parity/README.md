# docs/parity — 遷移機器已退役

唯一的遷移（Python 即時執行器 → rtcore daemon，#1303）已完成：`rtcore.json`、`tools/migration_gate.py` 與 `tools/migration_proof.py` 已刪除，land 的閘只剩 lint，不再有 `parity-proof` 任務。

退役路徑的守護由 tombstone 測試承擔：`tests/test_python_runner_retired.py`（lint 的 Tier-2 rules stage）在任何退役路徑、模組匯入或 `SP2_RTCORE` 開關回來時失敗，路徑清單在該檔內。遷移當時的對映清冊保留在 git 歷史中。

新的重寫遷移需要先由協調者訂定守護方式，再建立新的清冊與閘——舊的 `parity/2` 格式不再由任何工具 enforce。
