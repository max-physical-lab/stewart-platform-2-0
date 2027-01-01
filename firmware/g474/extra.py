"""PlatformIO script: the hard-float ABI on the link line too, float printf (the core's fault texts format numbers;
newlib-nano's printf has no %f unless asked), and FW_ID = fwid.fw_id: the sources without comments plus the build flags
(the build the board reports)."""

import hashlib
import re
import sys
from pathlib import Path

Import("env", "projenv")  # noqa: F821 — provided by PlatformIO's SCons (projenv: what the project's own sources compile with; a `post:` script's Append on env does not reach it)

here = Path(env["PROJECT_DIR"])  # noqa: F821 env is injected by PlatformIO's SCons (see line 8)
sys.path.insert(0, str(here))
from fwid import fw_id  # the one implementation of the id (firmware/g474/fwid.py)

# the build flags too (drg_st10_beat, ...): two arms of one source are two firmwares, and the host must tell them apart
flags = list(env.get("CPPDEFINES", [])) + list(env.get("BUILD_FLAGS", []))  # noqa: F821 env is injected by PlatformIO (see line 8)
# the headers that are hashed are the ones the include path compiles
_machines = re.findall(r"-I\s*machines/(\w+)", " ".join(str(f) for f in env.get("BUILD_FLAGS", [])))  # noqa: F821 env is injected by PlatformIO (see line 8)
if len(_machines) != 1:
    sys.exit("extra.py: a build names exactly one machine with -Imachines/<name>, got %r" % _machines)
crc = fw_id(here, flags, extra=tuple("machines/%s/%s" % (_machines[0], h) for h in ("machine.h", "board.h")))
print("FW_ID 0x%08X (%d build flags)" % (crc, len(flags)))


# the image's own sidecar, written only once the .bin exists (a failed build leaves no sidecar beside an old image): `<image>.fw_id` =
# "<id> <sha256 of the image>". tools/fw-flash.sh pins meta.fw to the id only when the sha is the image's (one id per image, not per directory)
def _write_fw_id(target, source, env):
    image = Path(target[0].get_abspath())
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    Path(str(image) + ".fw_id").write_text("0x%08X %s\n" % (crc, digest))


env.AddPostAction("$BUILD_DIR/${PROGNAME}.bin", _write_fw_id)  # noqa: F821 env is injected by PlatformIO (see line 8)

projenv.Append(CPPDEFINES=[("FW_ID", "0x%08XU" % crc)])  # noqa: F821 — main.c reads it: until now the board always reported fw 0
env.Append(  # noqa: F821 env is injected by PlatformIO (see line 8)
    LINKFLAGS=["-mfloat-abi=hard", "-mfpu=fpv4-sp-d16", "-Wl,-u,_printf_float", "-Wl,-Map=firmware.map"]
)
