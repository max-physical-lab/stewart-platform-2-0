"""A firmware image to the ESP32-C3 through the G474 (RealMachine.esp_flash, the `esp flash` verb): the ESP's end is
firmware/esp32c3-link/src/ota.h, the line format firmware/esp32c3-link/src/otaline.h.

    ota begin <size> <md5>   ->  ota ready …
    D<off><base64> …         ->  K<next offset> per line   (a window of WINDOW bytes in flight, none past a SECTOR boundary the ESP has
                                                          not confirmed; no progress for STALL s: back to the last K)
    ota end                  ->  ota done …                (the ESP checks the MD5 and the image, and sets it to boot)
    reboot, then info        ->  info elf=<the image's>    (the new image answers through the G474: both directions proven)
    ota confirm              ->  ota confirmed …           (else it rolls back by itself within its CONFIRM_MS)

Every data line rides the same checksummed link as any command; a line lost or garbled shows as a K that stops advancing, and the MD5 at
the end is the whole image's check (the NMEA checksum is 8 bits)."""

from __future__ import annotations

import base64
import hashlib
import time
from typing import TYPE_CHECKING

from host.machine import realesp

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

LINE_BYTES = 39  # image bytes per data line (otaline.h OTA_LINE_BYTES: 1 + 6 + 52 characters, a 60-character body)
WINDOW = 2048  # bytes sent ahead of the ESP's last K (its RX buffer holds 8192 B of lines: ~4800 B of image)
SECTOR = 4096  # the ESP writes its buffer to flash at each multiple of this (Update): nothing more goes until its K is past one
# (bench 2026-12-04, through the G474: all 25 resends of a 341 kB image followed a line that crossed a sector, 22-103 bytes past it;
# while the flash is written the ESP's UART receive interrupt does not run and its 128-byte FIFO overflows: bytes in flight are lost)
STALL = 0.5  # s with no K advancing before the lines from the last K go again
RESENDS = 50  # stalls in a row, with the ESP's K not moving, before the update is given up (aborted on the ESP); a K that advances starts the count again
FULL_WAIT = 0.002  # s before a line the G474 had no room for goes again
FULL_MAX = (
    4 * STALL
)  # s (link time) a line may wait for room: the G474 drains toward the ESP in ms, so a buffer still full after this is not draining
BOOT = 15.0  # s for the new image to answer after the reboot
RELINK = 10.0  # s a data line waits for a lost link to come back (the hub reconnects in ~1-2 s: #315); the ESP keeps its update meanwhile
MAGIC, DESC_ELF = (
    0xE9,
    176,
)  # an ESP image's first byte; its app description's ELF SHA-256 (esp_app_desc_t, after 24 + 8 header bytes)


def image_id(image: bytes) -> str:
    """The image's ELF SHA-256, 8 hex: what `info elf=` says once it runs. ValueError: not an ESP app image."""
    if (
        len(image) < DESC_ELF + 32 or image[0] != MAGIC or image[32:36] != b"\x32\x54\xcd\xab"
    ):  # (ESP_APP_DESC_MAGIC_WORD, little endian)
        raise ValueError("esp flash: not an ESP32 app image (its .bin from pio run: .pio/build/supermini/firmware.bin)")
    return image[DESC_ELF : DESC_ELF + 4].hex()


def _answer(link: LinkCore, text: str, want: str, wait: float = 2.0) -> str:
    """One command and the first answer line that starts with `want`; ValueError with the ESP's words otherwise."""
    got = realesp.send(link, text, wait)["lines"]
    for x in got:
        if x["text"].startswith(want):
            return x["text"]
    raise ValueError(f"esp flash: {text!r}: no {want!r} answer ({[x['text'] for x in got] or 'nothing'})")


def _put(link: LinkCore, text: str) -> None:
    """One line to the ESP; a full G474 buffer is waited out for FULL_MAX, then the update fails (ValueError): the hub's command loop never waits on it forever."""
    deadline = link.clock.now() + FULL_MAX
    while True:
        try:
            return realesp.put(link, text)
        except realesp.Full:
            if link.clock.now() >= deadline:
                raise ValueError(
                    f"esp flash: the G474's buffer toward the ESP stayed full for {FULL_MAX:g} s"
                ) from None
            time.sleep(link.clock.wall(FULL_WAIT))


def _ack(link: LinkCore, t0: float) -> int | None:
    """The ESP's latest K (the next offset it wants) since link time t0, newest first; ValueError on an `ota err`."""
    with link.cond:
        for t, m in reversed(link.aux_rx):
            if t < t0:
                return None
            if m.text.startswith("ota err"):
                raise ValueError(f"esp flash: {m.text}")
            if m.text.startswith("K"):
                return int(m.text[1:], 16)
    return None


def _relink(link: LinkCore, e: Exception) -> None:
    """Wait for a lost link to be up again (RELINK s); ValueError if it is not. Only the data lines do: a resent line is harmless (the
    ESP answers K and takes only the next byte it wants), but `ota end` or `reboot` sent twice is not (a reset on probation rolls back)."""
    deadline = time.monotonic() + RELINK
    while time.monotonic() < deadline:
        if link.lost is None and link.up:
            return
        time.sleep(0.05)
    raise ValueError(f"esp flash: the link did not come back within {RELINK:g} s ({e})") from e


def stream(link: LinkCore, image: bytes, t0: float) -> int:
    """The image's data lines, windowed on the ESP's K; the number of times it went back (a stall, or a link that was lost and came back)."""
    n = len(image)
    off = 0
    acked = 0
    resent = 0
    still = 0
    last = link.clock.now()
    while acked < n:
        k = _ack(link, t0)
        now = link.clock.now()
        if k is not None and k > acked:
            acked, last, still = k, now, 0
        if (
            off < n and off - acked < WINDOW and (off // SECTOR) * SECTOR <= acked
        ):  # (no sector boundary still unconfirmed)
            chunk = image[off : off + LINE_BYTES]
            try:
                _put(link, f"D{off:06x}{base64.b64encode(chunk).decode()}")
            except (
                realesp.NotSent
            ) as e:  # (the link was lost mid-update: back to the last K once it is up; lines in flight may be gone)
                _relink(link, e)
                resent += 1
                off, last = acked, link.clock.now()
                continue
            off += len(chunk)
        elif now - last > STALL:
            resent += 1
            still += 1
            if still > RESENDS:
                raise ValueError(f"esp flash: stuck at byte {acked} of {n} ({RESENDS} resends with no progress)")
            off, last = acked, now
        else:
            with link.cond:
                link.cond.wait(link.clock.wall(0.005))
    return resent


def flash(link: LinkCore, image: bytes) -> dict:
    """The update, then the new image's proof of life and its confirmation: {bytes, s, elf, slot, resent}. ValueError on any step (the
    ESP is left running the image it had: an update not ended never boots; one that does not answer rolls back by itself)."""
    elf = image_id(image)
    start = time.monotonic()
    ready = _answer(link, f"ota begin {len(image)} {hashlib.md5(image).hexdigest()}", "ota ")  # (ready, or its err)
    if not ready.startswith("ota ready"):
        raise ValueError(f"esp flash: {ready}")
    try:
        resent = stream(link, image, link.clock.now())
        done = _answer(link, "ota end", "ota ", 5.0)  # (the MD5 over the whole image)
        if not done.startswith("ota done"):
            raise ValueError(f"esp flash: {done}")
    except ValueError:
        realesp.send(link, "ota abort", 0.2)
        raise
    sent_s = round(time.monotonic() - start, 2)
    _answer(link, "reboot", "rebooting")
    info, deadline = None, time.monotonic() + BOOT
    while info is None and time.monotonic() < deadline:
        time.sleep(0.5)
        try:
            info = _answer(link, "info", "info ", 0.5)
        except ValueError:  # (still booting)
            continue
    if info is None:
        raise ValueError(f"esp flash: the new image did not answer within {BOOT:g} s (it rolls back by itself)")
    fields = dict(x.split("=", 1) for x in info.split()[1:])
    if fields.get("elf") != elf:
        raise ValueError(
            f"esp flash: running elf={fields.get('elf')}, not the image's {elf} (it did not boot: the old one runs)"
        )
    confirmed = _answer(link, "ota confirm", "ota ")
    if not confirmed.startswith("ota confirmed"):
        raise ValueError(f"esp flash: {confirmed}")
    link.log.add("esp_flash", bytes=len(image), elf=elf, slot=fields.get("slot"), resent=resent, s=sent_s)
    return {"bytes": len(image), "s": sent_s, "elf": elf, "slot": fields.get("slot"), "resent": resent}
