"""The ESP32-C3 firmware update through the G474 (host/machine/espota.py) against a stand-in for the ESP's end
(firmware/esp32c3-link/src/ota.cpp: K per data line, an out-of-order line answered with where it is, MD5 at the end, a reboot into an
image that must answer `info` with its ELF id): the whole image arrives in order, a lost line is resent from the last K, a G474 buffer
that is full is waited out, and an image that does not come up is reported, not confirmed."""

import base64
import hashlib
import math
import subprocess
import threading
from collections import deque
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import sessionopen
from host.emu import emulator, espwire
from host.link import wire
from host.machine.machine import AuxLink
from host.machine import espota, espaux
from host.rtclient.machine import RtMachine
from host.served import realcmd
from host.session import machsel
from tests.emufix import SCALE, powered
from tests.livestub import double_live, session_stub
from tests.rtstub import AuxRtMachine


def _image(n: int = 5000, elf: bytes = b"\x4e\xca\x0c\xfd") -> bytes:
    b = bytearray(n)
    b[0] = espota.MAGIC
    b[32:36] = b"\x32\x54\xcd\xab"
    b[espota.DESC_ELF : espota.DESC_ELF + 4] = elf
    for i in range(240, n):
        b[i] = (i * 7) & 0xFF
    return bytes(b)


class _Clock:
    def __init__(self):
        self.t = 0.0
        self.due: list = []  # (at, fn): what the ESP does later (a K once its flash write is done)

    def now(self) -> float:
        return self.t

    def wall(self, s: float) -> float:
        self.t += s  # (a wait passes link time: the stall timer runs)
        for x in [x for x in self.due if x[0] <= self.t]:
            self.due.remove(x)
            x[1]()
        return 0.0


class _Log:
    def add(self, *a, **k):
        pass


class _Esp:
    """The ESP's end of the protocol, answering as ota.cpp does (into the link's aux_rx, at link time)."""

    def __init__(self, link, drop=(), full=0, boots=True, deaf=0.0, outage=0):
        self.link, self.drop, self.full, self.boots, self.deaf = link, set(drop), full, boots, deaf
        self.deaf_until, self.lost, self.outage, self.puts = (
            -1.0,
            0,
            outage,
            0,
        )  # deaf: s a sector write keeps its UART from reading (lines then are lost)
        self.got, self.want, self.buf, self.md5, self.active, self.flashed, self.lines = (
            0,
            0,
            bytearray(),
            "",
            False,
            None,
            0,
        )
        self.running = b"\x00\x00\x00\x00"

    def say(self, text: str):
        self.lines += 1
        self.link.aux_rx.append((self.link.clock.now(), wire.AuxLine(self.lines, text)))

    def put(self, link, text: str):
        if self.full and text.startswith("D"):  # (a burst: only the data lines come fast enough to fill it)
            self.full -= 1
            raise espaux.Full("esp: the ESP link's transmit buffer is full")
        self.puts += 1
        if (
            self.outage and text.startswith("D") and self.puts > 40
        ):  # (the link lost mid-update for `outage` data lines: not carried)
            self.outage -= 1
            raise espaux.NotSent("esp: not sent (no reply to command 1 (the G474 applied none of our last 22 TARGETs))")
        if text.startswith("D"):
            self.data(int(text[1:7], 16), base64.b64decode(text[7:]))
        elif text.startswith("ota begin"):
            _, _, size, self.md5 = text.split()
            self.want, self.got, self.buf, self.active = int(size), 0, bytearray(), True
            self.say(f"ota ready {size} to app1")
        else:
            self.say(getattr(self, "on_" + text.replace(" ", "_"), lambda: "?")())

    def data(self, off: int, data: bytes):
        if (
            off in self.drop or self.link.clock.now() < self.deaf_until
        ):  # (lost on the way, or while the flash is written: no answer)
            self.drop.discard(off)
            self.lost += 1
            return
        if off == self.got:
            self.buf += data
            self.got += len(data)
            if (
                self.deaf and self.got // espota.SECTOR > (self.got - len(data)) // espota.SECTOR
            ):  # its K once the write is done
                self.deaf_until, k = self.link.clock.now() + self.deaf, f"K{self.got:06x}"
                self.link.clock.due.append((self.deaf_until, lambda: self.say(k)))
                return
        self.say(f"K{self.got:06x}")

    def on_ota_end(self) -> str:
        ok = self.got == self.want and hashlib.md5(self.buf).hexdigest() == self.md5
        self.flashed, self.active = bytes(self.buf) if ok else None, False
        return "ota done (reboot to run it)" if ok else "ota err end: MD5 Check Failed"

    def on_reboot(self) -> str:
        if self.flashed is not None and self.boots:
            self.running = self.flashed[espota.DESC_ELF : espota.DESC_ELF + 4]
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
        self.lost, self.up = None, True
        self.on_aux = None  # (espaux.send asks the link for its stream listener: none here)

    def stats_snapshot(self) -> dict:  # (AuxLink.stats_snapshot: a copy of the counters, as espaux reads them)
        return dict(self.stats)


@pytest.fixture
def esp(monkeypatch):
    def make(**kw):
        link = _Link()
        e = _Esp(link, **kw)
        monkeypatch.setattr(espaux, "put", e.put)
        return cast(AuxLink, link), e

    return make


def test_the_whole_image_arrives_in_order_and_the_new_image_is_confirmed(esp):
    link, e = esp(full=3)  # (and the G474's buffer was full three times: waited out)
    img = _image()
    got = espota.flash(link, img)
    assert e.flashed == img and got["elf"] == img[176:180].hex() and got["resent"] == 0 and got["slot"] == "app1"


def test_a_buffer_that_never_drains_fails_the_update_instead_of_waiting_forever(esp):
    """#1125: a G474 buffer toward the ESP that stays full ends the update (the ESP is told to abort); it does not hold the hub's command loop."""
    link, e = esp(full=10**9)
    with pytest.raises(ValueError, match="stayed full"):
        espota.flash(link, _image())
    assert e.flashed is None


def test_a_lost_line_is_sent_again_from_the_last_k(esp):
    link, e = esp(drop={39 * 10, 39 * 100})  # (two windows apart: each its own stall)
    img = _image()
    got = espota.flash(link, img)
    assert e.flashed == img and got["resent"] == 2


def test_many_lost_lines_far_apart_do_not_end_the_update_while_the_esp_keeps_advancing(esp):
    """12-12 on the bench: 50 stalls spread over a third of the image ended an update that was advancing the whole time; only stalls with
    no progress between them count."""
    drops = {
        39 * 60 * i for i in range(1, 56)
    }  # (55 lines lost, each over a window (2048 B) from the next: more stalls than RESENDS, each followed by progress)
    link, e = esp(drop=drops)
    img = _image(39 * 60 * 57)
    got = espota.flash(link, img)
    assert e.flashed == img and got["resent"] > espota.RESENDS


def test_nothing_is_sent_while_the_esp_writes_a_sector(esp):
    link, e = esp(deaf=0.03)  # (the ESP's flash write: 30 ms of a UART that drops what comes)
    img = _image(20000)
    got = espota.flash(link, img)
    assert e.flashed == img and e.lost == 0 and got["resent"] == 0


def test_a_link_lost_mid_update_comes_back_and_the_update_goes_on_from_the_last_k(esp):
    link, e = esp(outage=5)
    img = _image()
    got = espota.flash(link, img)
    assert e.flashed == img and got["resent"] == 5


def test_an_image_that_does_not_come_up_is_not_confirmed(esp):
    link, _ = esp(boots=False)
    with pytest.raises(ValueError, match="did not boot"):
        espota.flash(link, _image())


def test_what_is_not_an_esp_image_is_refused_before_anything_is_sent():
    with pytest.raises(ValueError, match="not an ESP32 app image"):
        espota.image_id(b"\x00" * 400)


def test_a_data_line_is_one_line_body():
    body = f"D{0xFFFFFF:06x}{base64.b64encode(bytes(espota.LINE_BYTES)).decode()}"
    assert len(body) == wire.AUX_TEXT - 1 and wire.aux_body_ok(body)


class _Rows:
    """The hub log's `add`, kept: (kind, fields) in order."""

    def __init__(self):
        self.rows: list = []

    def add(self, kind, **kw):
        self.rows.append((kind, kw))


def test_rtmachine_carries_the_update_through_the_daemon_and_logs_it():
    """The same update on RtMachine: every line goes to sp2-daemon's `aux` RPC through RtMachine.link (host/rtclient/auxlink.py
    `DaemonAuxLink`), the ESP's K and answers come back on it, and the hub log records the confirmed update as `esp_flash` (log:esp_flash,
    rtcore migration, in git history). The daemon is stood in for at its RPC (tests/rtstub.py AuxRtMachine): the RPC itself is
    tests/test_rtclient_e2e.py's."""
    log = _Rows()
    m: RtMachine = AuxRtMachine(lambda text: e.put(m.link, text), clock=cast(Any, _Clock()), log=cast(Any, log))
    e = _Esp(m.link)
    img = _image()
    got = espota.flash(cast(AuxLink, m.link), img)
    assert e.flashed == img and got["resent"] == 0
    assert {c for c, _ in m.sent} == {"aux"} and len(m.sent) == e.puts
    assert [r for r in log.rows if r[0] == "esp_flash"] == [
        ("esp_flash", {"bytes": len(img), "elf": img[176:180].hex(), "slot": "app1", "resent": 0, "s": got["s"]})
    ]


def test_the_esp_flash_verb_runs_on_an_rtmachine_and_logs_the_update():
    """The `esp flash` verb itself (host/served/realcmd.py `esp`, max-physical-lab/stewart-platform-2-0#1454) on RtMachine, the machine a REAL
    hub serves: the page's base64 image reaches the ESP through the daemon's `aux` RPC, the reply is the update's report, and the hub log
    records the confirmed update (log:esp_flash, rtcore migration, in git history). The daemon is stood in for at its RPC (tests/rtstub.py
    AuxRtMachine)."""
    log = _Rows()
    m: RtMachine = AuxRtMachine(lambda text: e.put(m.link, text), clock=cast(Any, _Clock()), log=cast(Any, log))
    e = _Esp(m.link)
    img = _image()
    out: list[dict] = []
    live = double_live(out.append, session=session_stub(machine=m))
    realcmd.esp(live, "page", {"action": "flash", "image": base64.b64encode(img).decode(), "id": 7})
    assert e.flashed == img
    assert (
        len(out) == 1
        and out[0]["type"] == "esp"
        and out[0]["to"] == "page"
        and out[0]["id"] == 7
        and out[0]["ok"] is True
    )
    assert (
        out[0]["data"]["bytes"] == len(img)
        and out[0]["data"]["elf"] == img[176:180].hex()
        and out[0]["data"]["resent"] == 0
    )
    assert {c for c, _ in m.sent} == {"aux"}
    assert [r[0] for r in log.rows if r[0] == "esp_flash"] == ["esp_flash"]


def test_an_update_goes_through_while_the_daemon_asks_for_the_imu_stream(tmp_path, monkeypatch):
    """The real daemon asks every 2 s while no sample comes (rtcore imu_range.rs), and the ESP takes none during an update: nothing goes again for it."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    popen, theirs, mine = subprocess.Popen, "host.emu.emulator", "tests.test_espota"  # (run as the emulator: _emulator)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: popen([mine if x == theirs else x for x in cmd], **kw))
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), prepare=False
    )
    try:
        link, img = s.machine.link, _image(60_000)
        got = espota.flash(link, img)
        said = [m.text for _, m in link.aux_rx]
        k = [i for i, x in enumerate(said) if x.startswith("K")]
        assert "ok imu rate=200" in said[k[0] : k[-1]], "no ask came during the update"
        assert got["resent"] == 0 and got["elf"] == img[176:180].hex()
        s.clock.sleep(3.0)
        assert espaux.flowing(s.machine), "the new image's stream was not asked for"
    finally:
        s.close()


def _emulator() -> None:
    """The emulator's process with `_Esp`'s end of the update on its ESP. As in the firmware an `imu cfg` holds the ESP for 30 ms (imu.cpp wake),
    an update takes no sample (main.cpp), and a restart takes a second, in which it hears nothing, and ends the stream (its `boot` line: lost here)."""

    class Wire(espwire.EspWire):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            clock = SimpleNamespace(now=lambda: self.t)
            self.end, self.busy, self.up = _Esp(SimpleNamespace(clock=clock, aux_rx=[])), 0.0, 0.0

        def next_event(self) -> float:
            return max(super().next_event(), self.busy, self.up)

        def pump(self) -> None:
            if self.t < self.up:
                self.board.app.aux_out()
            elif self.t < self.busy:
                self.rx += self.board.app.aux_out()
            else:
                super().pump()

        def answer(self, c: str) -> str:
            if c.startswith("imu"):
                said = super().answer(c)
                self.busy = self.t + 0.03 if "cfg" in c else self.busy
            else:
                self.end.put(None, c)
                said = self.end.link.aux_rx.pop()[1].text
            if c == "reboot":
                self.rate, self.up = 0, self.t + 1.0
            self.next_sample = math.inf if self.end.active else min(self.next_sample, self.t + 0.005)
            return said

    espwire.EspWire = Wire  # (the emulator builds this one)
    emulator.main()


if __name__ == "__main__":
    _emulator()
