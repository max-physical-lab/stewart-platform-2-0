"""host/client/api.py Client._wait(stir=True): a wait on work that tells its progress (a routines compile, a script start's certification)
runs out only after `timeout` s with no word of it, not `timeout` s in all (#416: a 120 s routine's walk took 150–220 s)."""

import threading
import time

from host.client.api import Client


def _bare() -> Client:
    """The state `_take` and `_wait` read, without a socket."""
    c = object.__new__(Client)
    c._cv = threading.Condition()
    c._closed, c.fatal = False, None
    c._frame, c._seq, c._refused, c.recorded, c.planned, c.ready_doc, c.answers = None, 0, [], [], [], None, {}
    c.stirred, c._certifying = 0.0, None
    return c


def _talk(c: Client, msgs: list[dict], every: float) -> threading.Thread:
    def run() -> None:
        for m in msgs:
            time.sleep(every)
            c._take(m)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_progress_words_keep_a_stirred_wait_alive_past_its_timeout():
    c = _bare()
    msgs = [{"type": "routines", "action": "progress", "fraction": k / 10} for k in range(8)] + [{"type": "routines", "id": "cli-1", "ok": True}]
    _talk(c, msgs, 0.1)  # (0.9 s in all, a word every 0.1 s)
    assert c._wait(lambda: "cli-1" in c.answers, 0.3, stir=True)


def test_a_frame_whose_certifying_changes_stirs_and_one_that_repeats_it_does_not():
    c = _bare()
    c._take({"type": "frame", "host": {"certifying": {"fraction": 0.1}}})
    first = c.stirred
    assert first > 0
    time.sleep(0.01)
    c._take({"type": "frame", "host": {"certifying": {"fraction": 0.1}}})
    assert c.stirred == first
    c._take({"type": "frame", "host": {"certifying": {"fraction": 0.2}}})
    assert c.stirred > first
    s = c.stirred
    c._take({"type": "frame", "host": {"certifying": None}})
    assert c.stirred == s


def test_silence_ends_a_stirred_wait_and_an_unstirred_one_ignores_words():
    c = _bare()
    t = time.monotonic()
    assert not c._wait(lambda: False, 0.2, stir=True)
    assert 0.15 < time.monotonic() - t < 0.6
    _talk(c, [{"type": "routines", "action": "progress"}] * 6, 0.05)
    t = time.monotonic()
    assert not c._wait(lambda: False, 0.15)  # (no stir: `timeout` in all, whatever is said)
    assert time.monotonic() - t < 0.5
