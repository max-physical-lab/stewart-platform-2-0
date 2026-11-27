"""PlatformIO script: the hard-float ABI on the link line too, float printf (the core's fault texts format numbers;
newlib-nano's printf has no %f unless asked), and FW_ID = the crc32 of the sources and the build flags (the build the board reports)."""

import zlib
from pathlib import Path

Import("env", "projenv")  # noqa: F821 — provided by PlatformIO's SCons (projenv: what the project's own sources compile with; a `post:` script's Append on env does not reach it)

here = Path(env["PROJECT_DIR"])  # noqa: F821
crc = 0
for p in sorted([*here.glob("core/*"), *here.glob("src/*"), *here.glob("include/*")]):
    crc = zlib.crc32(p.read_bytes(), crc)
# the build flags too (drg_st10_beat, _lock50, ...): two arms of one source are two firmwares, and the host must tell them apart
flags = sorted(repr(d) for d in list(env.get("CPPDEFINES", [])) + list(env.get("BUILD_FLAGS", [])))  # noqa: F821
crc = zlib.crc32(" ".join(flags).encode(), crc)
print("FW_ID 0x%08X (%d build flags)" % (crc, len(flags)))

projenv.Append(CPPDEFINES=[("FW_ID", "0x%08XU" % crc)])  # noqa: F821 — main.c reads it: until now the board always reported fw 0
env.Append(  # noqa: F821
    LINKFLAGS=["-mfloat-abi=hard", "-mfpu=fpv4-sp-d16", "-Wl,-u,_printf_float", "-Wl,-Map=firmware.map"],
)
