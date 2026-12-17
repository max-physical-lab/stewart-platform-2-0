"""The held-out ball-detection gate (#1168): the ping-pong balance trials of bench/heldout/scenes.json, cut to clips, scored by
bench/detecteval with this checkout's detector, and compared with bench/heldout/expected.txt.

Where the data is: the clips in SP2_HELDOUT (default ~/sp2-state/fixtures/detect-heldout), checksummed by bench/heldout/SHA256SUMS; the trial
recordings they were cut from in SP2_HELDOUT_SOURCE (default ~/sp2-state/heldout-src), checksummed by bench/heldout/SOURCES.sha256.
The sources are copies of felix's recordings (~/sp2-state/board and tapes): the originals, streamed through `xcat` into `shasum -a 256`
on 2026-12-17, hash to the same 40 values (SOURCES.sha256).

Each scene names the ball its trial ran with (the hub's SP2_BALL at record time) and the radius that trial's metadata recorded. The scorer
takes each clip's ball from there; nothing defaults, and a scene whose ball is missing or whose radius is not that ball's stops the gate.

  uv run python -m bench.heldout cut                 # clips from the sources; writes SHA256SUMS
  uv run python -m bench.heldout check               # verify the clips, score them, compare with expected.txt (exit 1 on a mismatch)
  uv run python -m bench.heldout check --record      # the same, and write expected.txt (once, by a person)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TypedDict, cast

from hw.ball import BALLS

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "bench" / "heldout"
SCENES = HERE / "scenes.json"
SUMS = HERE / "SHA256SUMS"
EXPECTED = HERE / "expected.txt"
# Absolute tolerance per number of a group line (percent, s, px). The same clips and detector reproduce the table exactly; the tolerance
# only absorbs a platform's last-bit float difference, which can move a count by a frame.
TOL = 0.5
RADIUS_TOL_MM = 0.05  # a trial's recorded radius is its ball's radius (hw/ball.py) up to float noise
GROUP = re.compile(r"\(\d+\) ")  # a group line has "(clips)"; a clip's line does not
NUMBER = re.compile(r"-?\d+(?:\.\d+)?|nan")


def data_dir() -> Path:
    return Path(os.environ.get("SP2_HELDOUT", "~/sp2-state/fixtures/detect-heldout")).expanduser()


def source_dir() -> Path:
    return Path(os.environ.get("SP2_HELDOUT_SOURCE", "~/sp2-state/heldout-src")).expanduser()


class Cut(TypedDict):
    at_s: float
    secs: float


class Scene(TypedDict):
    scene: str
    trial: str
    ball: str  # the hub's ball at record time (SP2_BALL): a name in hw/ball.py's BALLS
    recorded_radius_mm: float  # the trial's own meta.ball.radius_mm


class Spec(TypedDict):
    """The parts of bench/heldout/scenes.json that the gate and its tests read."""

    cut: Cut
    scenes: list[Scene]
    tuning_excluded: list[str]


def spec() -> Spec:
    return cast(Spec, json.loads(SCENES.read_text()))


def clip_of(scene: str) -> str:
    return f"pp-{scene}-0"


def unrecorded(s: Spec) -> list[str]:
    """The scenes with no ball, a ball hw/ball.py does not know, or a recorded radius that is not that ball's."""
    return [x["scene"] for x in s["scenes"] if not recorded_ok(x)]


def recorded_ok(x: Mapping[str, object]) -> bool:
    """One scene as scenes.json gave it: Scene's types say these keys exist, but the file may lack them, so read them as object."""
    ball, radius = x.get("ball"), x.get("recorded_radius_mm")
    if not isinstance(ball, str) or ball not in BALLS or not isinstance(radius, (int, float)):
        return False
    return abs(radius - BALLS[ball].radius_mm) <= RADIUS_TOL_MM


def refusal(scenes: list[str]) -> str:
    return (
        f"no recorded ball, or a radius that is not that ball's, for {', '.join(scenes)}. "
        f'Set each one\'s "ball" in {SCENES.relative_to(ROOT)} to the ball the hub ran with at record time '
        "(SP2_BALL in felix's env/real.env), and its \"recorded_radius_mm\" to the trial's meta.ball.radius_mm; "
        "then run `uv run python -m bench.heldout check` again."
    )


def balls_of(s: Spec) -> dict[str, str]:
    """Each clip's ball, for bench/detecteval's `score --balls`: the ball its scene's trial ran with."""
    return {clip_of(x["scene"]): x["ball"] for x in s["scenes"]}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def cut(s: Spec) -> None:
    flagged = unrecorded(s)
    if flagged:
        raise SystemExit(refusal(flagged))
    data, src = data_dir(), source_dir()
    data.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "SP2_STATE_DIR": str(src), "SP2_DETECT_EVAL": str(data)}
    for item in s["scenes"]:
        subprocess.run(
            [
                "uv",
                "run",
                "python",
                "-m",
                "bench.detecteval",
                "cut",
                item["trial"],
                "--clip",
                clip_of(item["scene"]),
                "--radius",
                str(BALLS[item["ball"]].radius_mm),
                "--at",
                str(s["cut"]["at_s"]),
                "--secs",
                str(s["cut"]["secs"]),
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )
    write_sums()


def write_sums() -> None:
    """SHA256SUMS of the clips in the data dir (the committed record of which clips the table was scored on)."""
    data = data_dir()
    names = sorted(p.name for p in data.glob("*.npz")) + ["calibration.json"]
    SUMS.write_text("".join(f"{sha256(data / n)}  {n}\n" for n in names))
    print(f"wrote {SUMS.relative_to(ROOT)} for {len(names)} files in {data}")


def verify() -> list[str]:
    """The clips that do not match SHA256SUMS (missing or changed): empty when the data is the committed data."""
    bad: list[str] = []
    for line in SUMS.read_text().splitlines():
        digest, name = line.split("  ", 1)
        path = data_dir() / name
        if not path.exists() or sha256(path) != digest:
            bad.append(name)
    return bad


def groups(text: str) -> list[str]:
    return [line for line in text.splitlines() if GROUP.search(line)]


def parse(line: str) -> tuple[str, list[float]]:
    m = GROUP.search(line)
    assert m is not None  # (the caller passes group lines only)
    return line[: m.start()].strip(), [float(x) for x in NUMBER.findall(line[m.end() :])]


def compare(got: list[str], want: list[str], tol: float = TOL) -> list[str]:
    """Each difference between the scored groups and the expected ones, by name and number: empty when they agree within tol."""
    out: list[str] = []
    if len(got) != len(want):
        out.append(f"{len(got)} groups scored, {len(want)} expected")
    for g, w in zip(got, want, strict=False):
        (gn, gv), (wn, wv) = parse(g), parse(w)
        if gn != wn or len(gv) != len(wv):
            out.append(f"group {gn!r} vs expected {wn!r}: {len(gv)} numbers vs {len(wv)}")
            continue
        for i, (a, b) in enumerate(zip(gv, wv, strict=True)):
            if a != a and b != b:  # both nan
                continue
            if not abs(a - b) <= tol:
                out.append(f"{gn} number {i}: {a} vs expected {b} (tolerance {tol})")
    return out


def check(record: bool) -> int:
    s = spec()
    flagged = unrecorded(s)
    if flagged:
        print(refusal(flagged))
        return 1
    bad = verify()
    if bad:
        print(f"clips not as committed (run `cut` on the sources, or fix SP2_HELDOUT): {', '.join(bad)}")
        return 1
    run = subprocess.run(
        ["uv", "run", "python", "-m", "bench.detecteval", "score", "--balls", json.dumps(balls_of(s))],
        cwd=ROOT,
        env={**os.environ, "SP2_DETECT_EVAL": str(data_dir())},
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        sys.stderr.write(run.stderr)
        return run.returncode
    got = groups(run.stdout)
    print("\n".join(got))
    if record:
        EXPECTED.write_text("\n".join(got) + "\n")
        print(f"wrote {EXPECTED.relative_to(ROOT)}")
        return 0
    want = groups(EXPECTED.read_text())
    diff = compare(got, want)
    print("PASS: the scored table matches bench/heldout/expected.txt" if not diff else "FAIL:\n  " + "\n  ".join(diff))
    return 1 if diff else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench.heldout", description="The held-out ball-detection gate (#1168).")
    sub = ap.add_subparsers(dest="verb", required=True)
    sub.add_parser("cut", help="clips from the trial sources, then their checksums")
    sub.add_parser("sums", help="checksums of the clips in the data dir")
    c = sub.add_parser("check", help="verify, score, compare")
    c.add_argument("--record", action="store_true", help="write expected.txt from this run")
    a = ap.parse_args(argv)
    if a.verb == "cut":
        cut(spec())
        return 0
    if a.verb == "sums":
        write_sums()
        return 0
    return check(a.record)
