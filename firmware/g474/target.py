"""What firmware/g474/flash.sh asks before it writes: both boards have the same USB id and both DFU devices look alike, so
an image is matched to its target by name (the USB product string, in the image and on the port) and by size. Also the
first contact with a board through DFU: `--read-only <dir>` (uploads only), and after it whether the board booted well
(firmware/g474/first_contact.sh)."""

from __future__ import annotations

import hashlib
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

FLASH_SIZE_ADDR = 0x1FFF75E0  # the chip's flash size in KB, 16 bits (RM0440)
IDCODE_ADDR = 0xE0042000  # DBGMCU_IDCODE; the ROM may refuse to read it
OPTION_ADDR = 0x1FFF7800  # the option area (RM0440); its length is the ROM's DFU layout's
FLASH_ADDR = 0x08000000
USB_ID = (0x0483, 0x5740)  # both boards' (board.h BOARD_USB_VID/PID)
RDP_OPEN = 0xAA  # option byte 0: no read protection (RM0440); any other level hides the flash, and lifting it erases it
WATCHDOG_RESET = 3  # core/fw_core.h fw_reset
DEV_ID = {"stewart": 0x469, "gimbal": 0x468}  # IDCODE's low 12 bits: the G47x and the G431 (RM0440)


class Refused(Exception):
    pass


def machine(name: str) -> dict:
    """What an image of `name` holds, read from its board header and linker script."""
    home = HERE / "machines" / name
    board = (home / "board.h").read_text()
    script = (home / "link.ld" if (home / "link.ld").exists() else HERE / "link.ld").read_text()
    ram = re.search(r"^\s*RAM\b.*ORIGIN\s*=\s*(0x\w+),\s*LENGTH\s*=\s*(\d+)K", script, re.M)
    product = re.search(r'#define BOARD_USB_PRODUCT\s+"([^"]+)"', board)
    assert ram and product, home
    return {"product": product[1], "sp": int(ram[1], 16) + int(ram[2]) * 1024}


def names() -> list[str]:
    return sorted(p.name for p in (HERE / "machines").iterdir() if (p / "board.h").exists())


def image_machine(image: bytes, named: str = "") -> str:
    """The machine this image was built for: initial stack pointer and product string agree, and with `named` when given."""
    found = [
        n
        for n in names()
        if image[:4] == struct.pack("<I", machine(n)["sp"]) and machine(n)["product"].encode() + b"\0" in image
    ]
    if len(found) != 1:
        raise Refused("this is not a controller image: its stack pointer and product string fit no machine")
    if named and named != found[0]:
        raise Refused(f"the image is the {found[0]}'s, not the {named}'s")
    return found[0]


def pick_port(name: str, ports: list[tuple[str, str]]) -> str:
    """The serial port (device, product) whose board says it is `name`; "" when there is none: another device's port is never taken."""
    mine = [d for d, product in ports if product == machine(name)["product"]]
    if mine:
        return mine[0]
    if ports:
        said = ", ".join(f"{d} ({product})" for d, product in ports)
        print(f"not the {name}'s, left alone: {said}", file=sys.stderr)
    return ""


def serial_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports

    return [(p.device, p.product or "") for p in list_ports.comports() if (p.vid, p.pid) == USB_ID]


def upload(dfu: str, alt: int, addr: int, size: int) -> bytes | None:
    """`size` bytes from `addr` of a board in DFU; None when the ROM does not give them. Never writes."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "read.bin"
        cmd = [dfu, "-a", str(alt), "-s", f"0x{addr:08X}:{size}:force", "-U", str(out)]
        subprocess.run(cmd, capture_output=True, check=False)
        data = out.read_bytes() if out.exists() else b""
    return data if len(data) == size else None


def dfu_list(dfu: str) -> str:
    return subprocess.run([dfu, "-l"], capture_output=True, text=True, check=False).stdout


def layout_bytes(listing: str, alt: int, addr: int) -> int | None:
    """The length of the area at `addr` as the ROM's DFU names it in `dfu-util -l` (DfuSe layout, e.g. `/0x08000000/256*02Kg`)."""
    found = re.search(rf'alt={alt}, name="[^"]*?/0x{addr:08X}/([^/"]+)', listing, re.I)
    parts = re.findall(r"(\d+)\*(\d+)\s*([KMB]?)[a-g]", found[1]) if found else []
    return sum(int(n) * int(size) * {"K": 1024, "M": 1 << 20}.get(unit, 1) for n, size, unit in parts) or None


def flash_kb(dfu: str) -> int | None:
    """The chip's flash size: its register, else the DFU layout (a G474's ROM may refuse to read the register)."""
    data = upload(dfu, 0, FLASH_SIZE_ADDR, 2)
    if data is not None:
        return struct.unpack("<H", data)[0]
    size = layout_bytes(dfu_list(dfu), 0, FLASH_ADDR)
    return size // 1024 if size else None


def check_die(name: str, idcode: bytes | None) -> None:
    """The die of the board in DFU, where its ROM tells it (the flash size is checked beside it)."""
    die = struct.unpack("<I", idcode)[0] & 0xFFF if idcode else None
    if die is not None and die != DEV_ID[name]:
        raise Refused(f"the board in DFU has chip id 0x{die:03X}: not a {name} board")


def check_fits(size: int, name: str, kb: int | None) -> None:
    if kb is None:
        if name != "stewart":
            raise Refused(
                "the chip's flash size cannot be read, so the board in DFU cannot be told (by hand: dfu-util)"
            )
        print("flash size not readable (register and DFU layout): written unchecked", file=sys.stderr)
        return
    # G474VE 512 KB; G431 128 KB, 64 KB on a CB-marked clone that carries a C8
    if kb not in {"stewart": (512,), "gimbal": (64, 128)}[name]:
        raise Refused(f"the board in DFU has {kb} KB of flash: not a {name} board")
    if size > kb * 1024:
        raise Refused(f"the image is {size} bytes and the chip has {kb} KB")


# ---- first contact with a CANable2 (DFU by its BOOT button) ----
def check_open(option: bytes | None) -> None:
    if option and option[0] != RDP_OPEN:
        raise Refused(f"read protection is on (RDP 0x{option[0]:02X}): the old firmware cannot be kept; do not flash")


LOG_ANSWER = rb"\|reset=(\d)(?s:.*?)usb n=(\d+) max="  # the reset cause, and the USB packets the board got since it booted


def check_booted(log: bytes, cold: bool = False) -> int:
    """The reset cause in the board's LOG! answer: one that answers and was not reset by its watchdog. `cold`: it was just
    powered up, so this LOG! is the first packet it got (a board that kept its power counts the earlier ones)."""
    said = re.search(LOG_ANSWER, log)
    if not said:
        raise Refused("the board does not answer LOG!")
    if int(said[1]) == WATCHDOG_RESET:
        raise Refused("the board's last reset was its watchdog's")
    if cold and int(said[2]):
        raise Refused("the board did not lose power")
    return int(said[1])


def ask_log(port: str) -> bytes:
    from serial import Serial

    got = b""
    with Serial(port, 115200, timeout=0.2) as link:
        link.write(b"LOG!\n")
        end = time.monotonic() + 3.0
        while time.monotonic() < end and not re.search(LOG_ANSWER, got):
            got += link.read(4096)
    return got


def read_only(dfu: str, out: Path) -> None:
    listing = dfu_list(dfu)
    kb = flash_kb(dfu)
    idcode = upload(dfu, 0, IDCODE_ADDR, 4)
    area = layout_bytes(listing, 1, OPTION_ADDR)
    option = upload(dfu, 1, OPTION_ADDR, area) if area else None
    image = upload(dfu, 0, FLASH_ADDR, kb * 1024) if kb else None
    out.mkdir(parents=True, exist_ok=True)
    report = [
        listing.strip(),
        f"flash size: {kb} KB" if kb else "flash size: NOT READ",
        f"chip id: 0x{struct.unpack('<I', idcode)[0]:08X}" if idcode else "chip id: NOT READ",
    ]
    for file, data in (("option-bytes.bin", option), ("flash.bin", image)):
        if data:
            (out / file).write_bytes(data)
            report.append(f"{file}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
        else:
            report.append(f"{file}: NOT READ")
    if option:
        report.append(f"RDP: 0x{option[0]:02X}")
    print("\n".join(report))
    check_open(option)
    if option is None or image is None:
        raise Refused("the backup is incomplete: there is no way back; do not flash (read protection?)")
    (out / "report.txt").write_text("\n".join(report) + "\n")  # (its presence says the backup is whole)


VERBS = {
    # <bin> [the machine the caller names] -> the machine
    "image": lambda bin, named="": print(image_machine(Path(bin).read_bytes(), named)),
    # <machine> -> its serial port, or nothing
    "port": lambda name: print(pick_port(name, serial_ports())),
    "fits": lambda bin, name, dfu: (
        check_die(name, upload(dfu, 0, IDCODE_ADDR, 4)),
        check_fits(Path(bin).stat().st_size, name, flash_kb(dfu)),
    ),
    # <machine> [cold] -> asks the board on its port for LOG!
    "booted": lambda name, cold="": print("reset cause", check_booted(ask_log(pick_port(name, serial_ports())), bool(cold))),
    "read-only": lambda dfu, out: read_only(dfu, Path(out)),
}


def main(argv: list[str]) -> int:
    try:
        VERBS[argv[0]](*argv[1:])
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
