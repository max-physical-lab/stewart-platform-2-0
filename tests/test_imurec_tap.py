"""#420: the tap writes only the ESP lines that arrived after it started, not the hub's AUX backlog from before the record (an earlier
stream's samples under another range, read at this record's scale), and each newer line once (host/analysis/imurec.py Tap)."""

import json

from host.analysis import imurec


class Hub:
    """`esp lines` answers with what `lines` holds (seq, age s against the reply, text); frames carry a link time."""

    def __init__(self, lines):
        self.lines = lines

    def ask(self, msg, timeout):
        assert msg["action"] == "lines"
        return {"lines": self.lines}

    def frame(self, fresh, timeout):
        return {"host": {"t": 12.5}}


def test_the_backlog_from_before_the_record_is_not_written_and_each_new_line_once(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(imurec.time, "monotonic", lambda: now[0])
    hub = Hub([{"seq": 7, "age": 80.0, "text": "imu old cfg"}, {"seq": 8, "age": 0.5, "text": "imu before start"}])
    tap = imurec.Tap(hub, tmp_path)
    tap.t0 = 99.8  # started 0.2 s ago: seq 8 arrived 0.3 s before it
    tap.read_once()
    now[0] = 100.1
    hub.lines = [*hub.lines, {"seq": 9, "age": 0.05, "text": "imu a"}, {"seq": 10, "age": 0.01, "text": "imu b"}]
    tap.read_once()
    tap.read_once()  # nothing newer: nothing written again
    tap.imu.close()
    tap.clock.close()
    got = [json.loads(x) for x in (tmp_path / "imu.jsonl").read_text().splitlines()]
    assert [g["seq"] for g in got] == [9, 10] and tap.n == 2 and tap.last == 10
    assert abs(got[0]["mono"] - 100.05) < 1e-9
