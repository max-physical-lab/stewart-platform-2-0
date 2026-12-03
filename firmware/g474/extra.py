"""PlatformIO script: the hard-float ABI on the link line too, float printf (the core's fault texts format numbers;
newlib-nano's printf has no %f unless asked), and FW_ID = fwid.fw_id: the sources without comments plus the build flags
(the build the board reports)."""

import sys
from pathlib import Path

Import("env", "projenv")  # noqa: F821 — provided by PlatformIO's SCons (projenv: what the project's own sources compile with; a `post:` script's Append on env does not reach it)

here = Path(env["PROJECT_DIR"])  # noqa: F821 env is injected by PlatformIO's SCons (see line 8)
sys.path.insert(0, str(here))
from fwid import fw_id  # the one implementation of the id (firmware/g474/fwid.py)

# the build flags too (drg_st10_beat, _lock50, ...): two arms of one source are two firmwares, and the host must tell them apart
flags = list(env.get("CPPDEFINES", [])) + list(env.get("BUILD_FLAGS", []))  # noqa: F821 env is injected by PlatformIO (see line 8)
crc = fw_id(here, flags)
print("FW_ID 0x%08X (%d build flags)" % (crc, len(flags)))

projenv.Append(CPPDEFINES=[("FW_ID", "0x%08XU" % crc)])  # noqa: F821 — main.c reads it: until now the board always reported fw 0
env.Append(  # noqa: F821 env is injected by PlatformIO (see line 8)
    LINKFLAGS=["-mfloat-abi=hard", "-mfpu=fpv4-sp-d16", "-Wl,-u,_printf_float", "-Wl,-Map=firmware.map"]
)
