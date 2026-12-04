"""The ESP32-C3 firmware update through the G474 (host/machine/espflash.py) against a stand-in for the ESP's end
(firmware/esp32c3-link/src/ota.cpp: K per data line, an out-of-order line answered with where it is, MD5 at the end, a reboot into an
image that must answer `info` with its ELF id): the whole image arrives in order, a lost line is resent from the last K, a G474 buffer
that is full is waited out, and an image that does not come up is reported, not confirmed."""

import base64
import hashlib
import threading
from collections import deque
from typing import cast

import pytest

from host.link import wire
from host.link.linkcore import LinkCore
from host.machine import espflash, realesp


def _image(n: int = 5000, elf: bytes = b"\x4e\xca\x0c\xfd") -> bytes:
    b = bytearray(n)
    b[0] = espflash.MAGIC
    b[32:36] = b"\x32\x54\xcd\xab"
    b[espflash.DESC_ELF : espflash.DESC_ELF + 4] = elf
    for i in range(240, n):
        b[i] = (i * 7) & 0xFF
    return bytes(b)


class _Clock:
    def __init__(self):
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def wall(self, s: float) -> float:
        self.t += s  # (a wait passes link time: the stall timer runs)
        return 0.0


class _Log:
    def add(self, *a, **k):
        pass


class _Esp:
    """The ESP's end of the protocol, answering as ota.cpp does (into the link's aux_rx, at link time)."""

    def __init__(self, link, drop=(), full=0, boots=True):
        self.link, self.drop, self.full, self.boots = link, set(drop), full, boots
        self.got, self.want, self.buf, self.md5, self.active, self.flashed, self.lines = 0, 0, bytearray(), "", False, None, 0
        self.running = b"\x00\x00\x00\x00"

    def say(self, text: str):
        self.lines += 1
        self.link.aux_rx.append((self.link.clock.now(), wire.AuxLine(self.lines, text)))

    def put(self, link, text: str):
        if self.full and text.startswith("D"):  # (a burst: only the data lines come fast enough to fill it)
            self.full -= 1
            raise realesp.Full("esp: the ESP link's transmit buffer is full")
        if text.startswith("D"):
            self.data(int(text[1:7], 16), base64.b64decode(text[7:]))
        elif text.startswith("ota begin"):
            _, _, size, self.md5 = text.split()
            self.want, self.got, self.buf, self.active = int(size), 0, bytearray(), True
            self.say(f"ota ready {size} to app1")
        else:
            self.say(getattr(self, "on_" + text.replace(" ", "_"), lambda: "?")())

    def data(self, off: int, data: bytes):
        if off in self.drop:  # (lost on the way: no answer)
            self.drop.discard(off)
            return
        if off == self.got:
            self.buf += data
            self.got += len(data)
        self.say(f"K{self.got:06x}")

    def on_ota_end(self) -> str:
        ok = self.got == self.want and hashlib.md5(self.buf).hexdigest() == self.md5
        self.flashed = bytes(self.buf) if ok else None
        return "ota done (reboot to run it)" if ok else "ota err end: MD5 Check Failed"

    def on_reboot(self) -> str:
        if self.flashed is not None and self.boots:
            self.running = self.flashed[espflash.DESC_ELF : espflash.DESC_ELF + 4]
        return "rebooting"

    def on_info(self) -> str:
        return f"info elf={self.running.hex()} slot=app1 probation=1 reset=3 up=900"

    def on_ota_confirm(self) -> str:
        return "ota confirmed app1"

    def on_ota_abort(self) -> str:
        return "ota aborted"


class _Link:
    def __init__(self):
        self.cond = threading.Condition()
        self.aux_rx: deque = deque(maxlen=1024)
        self.clock = _Clock()
        self.stats: dict = {}
        self.log = _Log()


@pytest.fixture
def esp(monkeypatch):
    def make(**kw):
        link = _Link()
        e = _Esp(link, **kw)
        monkeypatch.setattr(realesp, "put", e.put)
        return cast(LinkCore, link), e

    return make


def test_the_whole_image_arrives_in_order_and_the_new_image_is_confirmed(esp):
    link, e = esp(full=3)  # (and the G474's buffer was full three times: waited out)
    img = _image()
    got = espflash.flash(link, img)
    assert e.flashed == img and got["elf"] == img[176:180].hex() and got["resent"] == 0 and got["slot"] == "app1"


def test_a_lost_line_is_sent_again_from_the_last_k(esp):
    link, e = esp(drop={39 * 10, 39 * 100})  # (two windows apart: each its own stall)
    img = _image()
    got = espflash.flash(link, img)
    assert e.flashed == img and got["resent"] == 2


def test_an_image_that_does_not_come_up_is_not_confirmed(esp):
    link, _ = esp(boots=False)
    with pytest.raises(ValueError, match="did not boot"):
        espflash.flash(link, _image())


def test_what_is_not_an_esp_image_is_refused_before_anything_is_sent():
    with pytest.raises(ValueError, match="not an ESP32 app image"):
        espflash.image_id(b"\x00" * 400)


def test_a_data_line_is_one_line_body():
    body = f"D{0xFFFFFF:06x}{base64.b64encode(bytes(espflash.LINE_BYTES)).decode()}"
    assert len(body) == wire.AUX_TEXT - 1 and wire.aux_body_ok(body)
