"""What firmware/g474/flash.sh asks before it writes: both boards have the same USB id and both DFU devices look alike, so
an image is matched to its target by name (the USB product string, in the image and on the port) and by size. Also the two
first-contact commands of the CANable2 that go through DFU: `--read-only <dir>` (uploads only) and `--lock-boot <bin>`."""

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
sys.path.insert(0, str(HERE.parents[1]))

FLASH_SIZE_ADDR = 0x1FFF75E0  # the chip's flash size in KB, 16 bits (RM0440)
IDCODE_ADDR = 0xE0042000  # DBGMCU_IDCODE; the ROM may refuse to read it
OPTION_ADDR, OPTION_BYTES = 0x1FFF7800, 48  # a G431's option area (RM0440); the read back tells if it is not
FLASH_ADDR = 0x08000000
N_SWBOOT0, N_BOOT0 = 1 << 26, 1 << 27  # FLASH_OPTR
STATUS = 0x81  # host/base/linkvocab.py T_STATUS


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
    """The serial port (device, product) whose board says it is `name`; "" when there is no usbmodem port at all."""
    mine = [d for d, product in ports if product == machine(name)["product"]]
    if mine:
        return mine[0]
    if ports:
        said = ", ".join(f"{d} ({product})" for d, product in ports)
        raise Refused(f"no serial port is the {name}'s: {said}. Put the intended board into DFU and name the machine")
    return ""


def serial_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports

    return [(p.device, p.product or "") for p in list_ports.comports() if "usbmodem" in p.device]


def upload(dfu: str, alt: int, addr: int, size: int) -> bytes | None:
    """`size` bytes from `addr` of a board in DFU; None when the ROM does not give them. Never writes."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "read.bin"
        cmd = [dfu, "-a", str(alt), "-s", f"0x{addr:08X}:{size}:force", "-U", str(out)]
        subprocess.run(cmd, capture_output=True, check=False)
        data = out.read_bytes() if out.exists() else b""
    return data if len(data) == size else None


def flash_kb(dfu: str) -> int | None:
    data = upload(dfu, 0, FLASH_SIZE_ADDR, 2)
    return None if data is None else struct.unpack("<H", data)[0]


def check_fits(size: int, name: str, kb: int | None, identified: bool) -> None:
    """A board already named by its serial port may go on without a size reading; one only known to be in DFU may not."""
    if kb is None:
        if not identified:
            raise Refused("the chip's flash size cannot be read, so the board in DFU cannot be told (by hand: dfu-util)")
        print("flash size not readable; the serial port already named the board", file=sys.stderr)
        return
    # G474VE 512 KB; G431 128 KB, 64 KB on a CB-marked clone that carries a C8
    if kb not in {"stewart": (512,), "gimbal": (64, 128)}[name]:
        raise Refused(f"the board in DFU has {kb} KB of flash: not a {name} board")
    if size > kb * 1024:
        raise Refused(f"the image is {size} bytes and the chip has {kb} KB")


# ---- first contact with a CANable2 (DFU by its BOOT button) ----
def read_only(dfu: str, out: Path) -> None:
    listing = subprocess.run([dfu, "-l"], capture_output=True, text=True, check=False).stdout
    kb = flash_kb(dfu)
    idcode = upload(dfu, 0, IDCODE_ADDR, 4)
    option = upload(dfu, 1, OPTION_ADDR, OPTION_BYTES)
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
    (out / "report.txt").write_text("\n".join(report) + "\n")
    print("\n".join(report))
    if image is None:
        raise Refused("the old firmware was not read out: there is no way back to it; do not flash (read protection?)")


def running_fw_id(port: str, seconds: float = 2.0) -> int | None:
    """The FW_ID the running image reports in its STATUS frames."""
    import serial

    from host.link.wireframe import WireError, cobs_decode, crc16

    with serial.Serial(port, 115200, timeout=0.1) as link:
        buf, end = b"", time.monotonic() + seconds
        while time.monotonic() < end:
            buf += link.read(512)
            for raw in buf.split(b"\0")[:-1]:
                try:
                    body = cobs_decode(raw)
                except WireError:
                    continue
                if len(body) > 11 and body[0] == STATUS and crc16(body[:-2]) == struct.unpack("<H", body[-2:])[0]:
                    return struct.unpack_from("<I", body, 5)[0]
            buf = buf[-1024:]
    return None


def boot_from_flash(option: bytes) -> bytes:
    """The option bytes with BOOT0 taken from nBOOT0 = 1 (main flash), not from PB8: two bits and their complements."""
    value, complement = struct.unpack_from("<II", option)
    if complement != value ^ 0xFFFFFFFF:
        raise Refused(f"option word 0x{value:08X} is not followed by its complement: not the layout this writes")
    new = (value & ~N_SWBOOT0) | N_BOOT0
    return struct.pack("<II", new, new ^ 0xFFFFFFFF) + option[8:]


def lock_boot(dfu: str, image: Path) -> None:
    data = image.read_bytes()
    name = image_machine(data)
    if name != "gimbal":
        raise Refused("only the CANable2 shares BOOT0 with CAN RX; the Stewart's board keeps its jumper")
    want = int(Path(f"{image}.fw_id").read_text().split()[0], 16)
    port = pick_port(name, serial_ports())
    got = running_fw_id(port) if port else None
    if got != want:
        running = "nothing" if got is None else f"0x{got:08X}"
        raise Refused(f"flash this image and let it run first: wanted FW_ID 0x{want:08X}, the board shows {running}")
    print(f"running: FW_ID 0x{got:08X} on {port}")

    def into_dfu() -> None:
        with open(pick_port(name, serial_ports()), "wb", buffering=0) as link:
            link.write(b"DFU!\n")
        for _ in range(50):
            time.sleep(0.2)
            if "0483:df11" in subprocess.run([dfu, "-l"], capture_output=True, text=True, check=False).stdout:
                return
        raise Refused("the running image did not go to DFU: nothing was written, and the boot pin must stay as it is")

    into_dfu()
    old = upload(dfu, 1, OPTION_ADDR, OPTION_BYTES)
    if old is None:
        raise Refused("the option bytes cannot be read: nothing was written")
    new = boot_from_flash(old)
    print(f"option bytes before: {old.hex()}\noption bytes after:  {new.hex()}")
    if new != old:
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "option.bin"
            file.write_bytes(new)
            # its status tells nothing: loading option bytes resets the chip under dfu-util; the read back is the check
            subprocess.run([dfu, "-a", "1", "-s", f"0x{OPTION_ADDR:08X}:force", "-D", str(file)], check=False)
        time.sleep(3.0)
        into_dfu()
        back = upload(dfu, 1, OPTION_ADDR, OPTION_BYTES)
        if back != new:
            raise Refused(f"read back {back.hex() if back else 'nothing'}: do not unplug; write option-bytes.bin back")
    print("done: the board boots flash whatever PB8 does; the BOOT button no longer works. Unplug and plug it back")


VERBS = {
    # <bin> [the machine the caller names] -> the machine
    "image": lambda bin, named="": print(image_machine(Path(bin).read_bytes(), named)),
    # <machine> -> its serial port, or nothing
    "port": lambda name: print(pick_port(name, serial_ports())),
    "fits": lambda bin, name, dfu, seen: check_fits(Path(bin).stat().st_size, name, flash_kb(dfu), seen == "1"),
    "read-only": lambda dfu, out: read_only(dfu, Path(out)),
    "lock-boot": lambda dfu, bin: lock_boot(dfu, Path(bin)),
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
