"""A recording start the G474 refuses (#1698): the share is given back where the refusal is known, not at
the holder's later stop, and the refusal stop racing a detach stop gives it up exactly once; `settle`
waits for the give thread the starter starts. The ESP fake is tests/espstub.py's (the production
`espaux.Heard`, gate and listener), the machine resting_machine (tests/livestub.py)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from host.machine import espaux
from host.sense import imumount as IM
from host.served import recimu
from tests.espstub import CFG, Esp, sends_to
from tests.livestub import resting_machine


def test_a_refused_recording_start_holds_no_share_and_its_stop_sends_nothing(monkeypatch):
    """#1698: a start the G474 refuses gives the share back where the refusal is known (the starter), not at the
    holder's later stop: `n` is 0 before any stop, and that stop neither counts again nor sends `imu 0` for a
    stream that never started."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp, refuse=f"imu {recimu.IMU_HZ}")
    bad = recimu.begin(machine)
    assert bad is not None and bad.starter is not None
    bad.starter.join(5.0)
    assert not bad.report["started"] and "refused" in bad.report and not esp.stream
    assert esp.on_aux.share.n == 0 and not esp.on_aux.share.ours
    esp.sent.clear()
    bad.stop()
    bad.settle()
    assert esp.sent == [] and esp.on_aux.share.n == 0


def test_a_refusal_and_a_detach_stopping_together_give_the_share_up_once(monkeypatch):
    """The starter's refusal stop and the holder's detach stop race: exactly one of them gives the share up, so `n`
    ends at 0 (not -1) however the check-and-set interleaves. The starter is held between the claim's check and its
    set through the public `give_up_hook` seam (recimu: a test seam), released only once the detach's claim has had
    its chance: an unchecked claim reaches the hook at once and both give (red); the locked claim makes it wait."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    allow_refusal = threading.Event()
    gives: list[int] = []
    gave = threading.Event()
    given = recimu.give

    def send(_link, text, wait):
        if text == f"imu {recimu.IMU_HZ}":
            assert allow_refusal.wait(5)
            raise espaux.Full("esp: transmit buffer is full")
        return esp.esp(text, wait)

    def counting_give(*args, **kwargs):
        gives.append(1)
        gave.set()
        return given(*args, **kwargs)

    monkeypatch.setattr(espaux, "send", send)
    monkeypatch.setattr(recimu, "give", counting_give)
    bad = recimu.begin(machine)
    assert bad is not None and bad.starter is not None
    starter_ident = bad.starter.ident
    entered, release, other_claimed = threading.Event(), threading.Event(), threading.Event()

    def hook() -> None:
        if threading.get_ident() == starter_ident:
            entered.set()
            release.wait(5)
        else:
            other_claimed.set()

    bad.give_up_hook = hook  # (set before the refusal lands: the starter is still held in its send)
    allow_refusal.set()
    assert entered.wait(5)  # the starter is between the check and the set
    detach = threading.Thread(target=bad.stop, name="detach-stop", daemon=True)
    detach.start()
    if other_claimed.wait(0.5):  # (an unchecked claim reaches the hook at once; a locked one waits on the lock)
        assert gave.wait(5)  # the detach's give is in: its set is done
    release.set()
    detach.join(5)
    bad.settle()
    assert not detach.is_alive()
    assert gives == [1] and esp.on_aux.share.n == 0


def test_settle_waits_for_the_give_thread_the_starter_starts(monkeypatch):
    """`settle` joins the starter first and only then reads `_end`: a refusal whose stop starts the give thread
    (a newer starter holds the share, so ours was not cleared) is waited for, not left sending after settle."""
    share = espaux.Share()
    share.n, share.ours = 1, True  # (begin already counted this hold)
    allow_refuse, stop_entered, stop_finish = threading.Event(), threading.Event(), threading.Event()

    def send(_link, text, wait):
        if text == IM.RANGE.command:
            return {"lines": [{"text": CFG}]}
        if text == f"imu {recimu.IMU_HZ}":
            assert allow_refuse.wait(5)
            raise espaux.Full("esp: transmit buffer is full")
        if text == "imu 0":
            stop_entered.set()
            assert stop_finish.wait(5)
            return {"lines": [{"text": "ok imu rate=0"}]}
        raise AssertionError(text)

    monkeypatch.setattr(espaux, "send", send)
    stream = recimu.ImuStream(SimpleNamespace(on_aux=None), share, was_on=False)
    superseded = threading.Thread(target=lambda: None)
    superseded.start()
    superseded.join()
    share.starter = superseded  # (a newer starter's claim: this refusal does not clear `ours`)
    settling = threading.Thread(target=lambda: stream.settle(timeout=10.0), name="settle-test", daemon=True)
    settling.start()
    allow_refuse.set()
    assert stop_entered.wait(5)  # the starter's give thread is sending `imu 0`
    settling.join(0.5)
    assert settling.is_alive(), "settle returned while the starter's give thread was still sending"
    stop_finish.set()
    settling.join(5)
    assert not settling.is_alive()
    assert stream.report["stopped"] is True and share.n == 0 and not share.ours
