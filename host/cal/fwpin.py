"""Pin the calibration's firmware id to the image just flashed: meta.fw := the image's FW_ID (tools/fw-flash.sh runs this after a successful
flash, before the hub starts). The host refuses a board whose STATUS fw differs from meta.fw (host/link/calmodel.py expected_fw), so a flash
without this pin locks the real machine out. One writer of meta.fw: this module (CalStore.update, actor bringup:fw-pin).

    uv run python -m host.cal.fwpin <0xXXXXXXXX> <image>      exit 0 pinned | 2 usage or a malformed id | 1 the write failed
"""

from __future__ import annotations

import os
import re
import sys

from .calstore import CalStore

ACTOR = "bringup:fw-pin"
_ID = re.compile(r"0x[0-9A-Fa-f]{1,8}")


def pin(fw_id: str, image: str, path=None):
    """Write meta.fw = "0x%08X" (rev+1, history actor ACTOR). Raises ValueError on a malformed id."""
    if not _ID.fullmatch(fw_id):
        raise ValueError(f"not a FW_ID: {fw_id!r} (want 0x%08X)")
    value = "0x%08X" % int(fw_id, 16)
    reason = f"pin G474 FW_ID {value} (image {os.path.basename(image)})"

    def fn(doc: dict) -> None:
        doc.setdefault("meta", {})["fw"] = value

    return CalStore(path).update(ACTOR, reason, fn)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: uv run python -m host.cal.fwpin <0xXXXXXXXX> <image>", file=sys.stderr)
        return 2
    if not _ID.fullmatch(argv[0]):
        print(f"meta.fw NOT pinned: not a FW_ID: {argv[0]!r} (want 0x%08X)", file=sys.stderr)
        return 2
    try:
        doc = pin(argv[0], argv[1])
    except (
        OSError,
        RuntimeError,
        ValueError,
    ) as e:  # a refused or failed write (Conflict, a calibration that does not validate, an actor refused): the calibration is as it was
        print(f"meta.fw NOT pinned: {e}", file=sys.stderr)
        return 1
    print(f"pinned meta.fw {doc.get('meta', {}).get('fw')} (rev {doc.get('rev')})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
