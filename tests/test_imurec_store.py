"""The level a recording measured is stored over a connection opened after its analysis (host/analysis/imurec.py store_level): the analysis
runs longer than the hub keeps a silent page, so the recording's own connection cannot carry the store (#869)."""

from host.analysis import imuana, imurec


def test_the_store_connects_after_the_analysis_claims_and_closes(tmp_path, monkeypatch):
    calls: list[str] = []

    class Hub:
        def claim(self):
            calls.append("claim")

        def ask(self, msg, timeout):
            calls.append(f"{msg['action']} {msg['kind']} {msg['name']}")
            return {}

        def close(self):
            calls.append("close")

    def connect():
        calls.append("connect")
        return Hub()

    def level(d):
        calls.append("analyse")
        return {"why": []}

    monkeypatch.setattr(imuana, "level", level)
    d = tmp_path / "level-x"
    d.mkdir()
    assert imurec.store_level(d, connect) == 0
    assert calls == ["analyse", "connect", "claim", "adopt level level-x", "close"]
