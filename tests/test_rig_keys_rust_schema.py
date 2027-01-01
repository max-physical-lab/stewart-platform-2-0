"""The daemon's rig subset is pinned to the geometry Python reads: every key kin/crank.py's CrankIK takes from the built rig
(platform.center; per leg joints[0].point/dir, lower, upper, mount.R/t) exists in the Rust structs of
rtcore/crates/sp2-daemon/src/machine/stewart.rs (RigFile/PlatformSpec/LegSpec/JointSpec/MountSpec) and in the built rig JSON.

The daemon reads only that subset by design (it ignores the rest silently, no deny_unknown_fields), so the danger this pins is the
other direction: a rig rebuild adding or renaming a geometry key Python consumes while the daemon keeps the old geometry. Adding a
Rust field must update the pinned sets below consciously."""

import re
from pathlib import Path

from core.rig import rig_of

ROOT = Path(__file__).resolve().parent.parent
RIG_RS = (ROOT / "rtcore/crates/sp2-daemon/src/machine/stewart.rs").read_text()
CRANK_PY = (ROOT / "kin/crank.py").read_text()

# the JSON keys each Rust struct deserializes (serde renames applied: MountSpec.r is "R")
PINNED = {
    "RigFile": {"platform", "legs"},
    "PlatformSpec": {"center"},
    "LegSpec": {"joints", "lower", "upper", "mount"},
    "JointSpec": {"point", "dir"},
    "MountSpec": {"R", "t"},
}
# the built rig's paths CrankIK reads, per Rust struct that owns the key
CRANKIK_KEYS = {
    "PlatformSpec": {"center"},
    "LegSpec": {"joints", "lower", "upper", "mount"},
    "JointSpec": {"point", "dir"},
    "MountSpec": {"R", "t"},
}


def _rust_struct_keys() -> dict[str, set[str]]:
    out = {}
    for name, body in re.findall(r"struct (\w+) \{(.*?)\n\}", RIG_RS, re.S):
        keys: set[str] = set()
        rename = None
        for line in body.splitlines():
            if (m := re.search(r'rename = "(\w+)"', line)) is not None:
                rename = m.group(1)
            elif (m := re.match(r"\s*(?:pub\s+)?(\w+):", line)) is not None:
                keys.add(rename or m.group(1))
                rename = None
        out[name] = keys
    return out


def test_the_rust_rig_structs_hold_exactly_the_pinned_keys():
    structs = _rust_struct_keys()
    for name, pinned in PINNED.items():
        assert structs.get(name) == pinned, f"{name}: {sorted(structs.get(name, set()))} != pinned {sorted(pinned)}"


def test_every_key_crankik_reads_exists_in_the_rust_structs():
    for struct, keys in CRANKIK_KEYS.items():
        assert keys <= _rust_struct_keys()[struct], f"{struct}: CrankIK reads {sorted(keys)} outside the Rust struct"
    # (and CrankIK really reads them: the literals are in kin/crank.py, so a rename there breaks this, not just here)
    for literal in (
        'rig["platform"]["center"]',
        'g["joints"][0]',
        'a["point"]',
        'a["dir"]',
        'g["lower"]',
        'g["upper"]',
        'g["mount"]["R"]',
        'g["mount"]["t"]',
    ):
        assert literal in CRANK_PY, f"kin/crank.py no longer reads {literal}: update CRANKIK_KEYS"


def test_every_rust_required_key_exists_in_the_built_rig():
    m = re.search(r"#define FW_N (\d+)", (ROOT / "firmware/g474/machines/stewart/machine.h").read_text())
    assert m is not None
    legs_n = int(m.group(1))
    rig = rig_of()
    assert len(rig["platform"]["center"]) == 3
    assert len(rig["legs"]) == legs_n
    for leg in rig["legs"]:
        assert len(leg["joints"][0]["point"]) == 3 and len(leg["joints"][0]["dir"]) == 3
        assert len(leg["lower"]) == 3 and len(leg["upper"]) == 3
        assert len(leg["mount"]["R"]) == 3 and all(len(row) == 3 for row in leg["mount"]["R"])
        assert len(leg["mount"]["t"]) == 3
