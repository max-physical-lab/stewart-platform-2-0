"""The freshness judgement of the built assets: the one place that says whether a Plant, a deploy or a harvest may use them.

A Plant refuses, in this order (plant/plant.py Plant.__init__ asks plant/fresh.py admit(), which asks these functions):
  1. the motion space: constrained(xml) — stewart XML's motion_space stamp is motion_space JSON's signature (`npm run space`);
  2. the build: build_check(xml) — content hashes of its inputs (`npm run assets`); and the display model beside it, display_check
     (its input is the model GLB, its terms twin/displayterms.py: `npm run display`);
  3. the motion space's signature: signature_check(xml, signature) — the space the rig, catalog and joint tables define now;
and a session (the planner's chatter budget) by host/rules/plan.py through delivery_check():
  4. the delivery: delivery JSON measured on this timing model (host/machine/timing.py; `npm run delivery`);
  5. the ball lag: ball lag JSON fitted on these inputs and this protocol (host/machine/balllag.py; `npm run lag`), judged with the
     delivery: Balance alone reads it (ball_lag), so a Plant or a move never waits on it, but a deploy refuses assets without it;
plus the provenance's own stale products (source/provenance.py report(): the lines `npm run assets` prints).
This asks the same functions, so the gate trips exactly when the test would, and it names which check refused and its command.
No mtime anywhere: a checkout that touches files without changing them is not stale.

This module imports no simulator and no package that loads one, at import or in any check the real hub's judge runs. The motion
space's signature (space/signature.py) is imported when its check runs: numba and scipy, not the collision library. Terms that
belong to another module are asked through source/provenance.py's TERMS table (resolved where they are read), so the real hub's
deployinfo.assets() judges with no MuJoCo or coal loaded (tests/test_real_no_sim_imports.py).

    uv run python -m source.assetsfresh [DIR | --repair [--defer] | --repairable DIR | --built | --switch MACHINE]   # 0 fresh | 1 stale: a line on stderr per refusal, check and fix |
                                            #   2 the check itself crashed (a traceback on stderr: not a stale product, so no rebuild)
the pair check (rig JSON with stewart XML, MuJoCo behind it) is host/tools/assetspair.py, a command of its own above this leaf judge.
The deploy (deploy/deploy-felix.sh) and the harvest (deploy/harvest-assets.sh) both ask only this; neither judges freshness itself.
"""

from __future__ import annotations

import json
import subprocess
import sys
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from core import paths
from source import provenance, renewal


STAMP_CHECK = "check: collision stamp, twin/tessellation.py stamp_problem; `uv run python -m twin.restamp` when the meshes are unchanged"


def constrained(xml: Path) -> tuple[str, np.ndarray, dict | None]:
    """(The motion space `xml` was constrained for (space/constrain.py), its home pose: the rest pose with the widest tilt cone
    (mm, deg), the balancer's certified tilt caps there: home.balance); refuses a model without one or one older than
    motion_space JSON beside it."""
    texts = {t.get("name"): t.get("data") for t in ET.parse(xml).iter("text")}
    space = xml.parent / "motion_space.json"
    if not space.exists():
        raise RuntimeError(f"no {space.parent.name}/{space.name}: run `npm run space`")
    data = json.loads(space.read_text())
    want = data["signature"]
    if texts.get("motion_space") != want:
        raise RuntimeError(
            f"{xml.name} is not constrained by {xml.parent.name}/motion_space.json ({texts.get('motion_space')} vs {want}): run `npm run space`"
        )
    return want, np.array(data["home"]["pose"], float), data["home"].get("balance")


def build_check(xml: Path) -> None:
    """RuntimeError when the build beside `xml` was made from other inputs (its STEPs, materials): source/provenance.py "build"."""
    provenance.check("build", terms=provenance.terms_now("build"), path=xml.parent / "provenance.json")


def display_check(assets: Path) -> None:
    """RuntimeError unless display GLB beside `assets` is the bake of the model GLB beside it now, under the display terms
    (twin/displayterms.py; source/provenance.py "display GLB"). A file with no record is refused too: the pages would draw
    what it holds, which was never judged (#488)."""
    assets = Path(assets)
    for name in ("model_display.glb", "model_preview.glb"):
        if not (assets / name).is_file():
            raise RuntimeError(f"no {assets.name}/{name}: run `npm run display`")
    if "model_display.glb" not in provenance.read(assets / "provenance.json"):
        raise RuntimeError(f"{assets.name}/model_display.glb has no provenance record: run `npm run display`")
    provenance.check(
        "model_display.glb", terms=provenance.terms_now("model_display.glb"), path=assets / "provenance.json"
    )


def built_on(assets: Path) -> str:
    """Where the assets beside `assets` were built (provenance JSON's build platform and commit), for a refusal."""
    try:
        build = json.loads((assets / "provenance.json").read_text())["build"]
        return f"built on {build['platform']} at {build['commit']}"
    except (OSError, ValueError, KeyError):
        return "built on an unknown platform (no provenance.json)"


def collision_check(assets: Path) -> None:
    """RuntimeError when collision.npz beside `assets` carries another stamp than the one a session open expects (twin/tessellation.py
    stamp_problem, the function space/scene.py refuses with): a hub that answers /api/deploy would refuse every session (#467)."""
    from twin.tessellation import stamp_problem  # lazy: source.closure installs its recorder at import

    npz = Path(assets) / "collision.npz"
    if not npz.is_file():
        raise RuntimeError(f"no {npz.parent.name}/{npz.name}: run `npm run assets`")
    if problem := stamp_problem(npz):
        raise RuntimeError(problem)


def signature_check(xml: Path, signature: str) -> None:
    """RuntimeError unless motion_space JSON (its `signature`) is the space the assets beside `xml` define now (space/signature.py)."""
    from space.signature import (
        assets_signature,
    )  # lazy: numba, scipy (the sweep's libraries; read only when this check runs)

    where = f"{xml.parent.name}/motion_space.json"
    if (now := assets_signature(xml.parent)) != signature:
        raise RuntimeError(
            f"{where} is not the motion space the assets beside it define now "
            f"({signature} vs {now}; assets {built_on(xml.parent)}): harvest them, don't rebuild here; "
            "run `npm run space` only on the machine that builds the record"
        )


def delivery_check(path: Path | None = None) -> float:
    """s: the measured band beyond the even step; RuntimeError when the measurement is missing or was made on another timing model."""
    path = paths.delivery_json() if path is None else path
    if not path.exists():
        raise RuntimeError(f"no {path.parent.name}/{path.name}: run `uv run python -m host.session.delivery`")
    js = json.loads(path.read_text())
    now = provenance.terms_now("delivery.json", path.parent)  # the judged directory's own stewart and rig
    if js["timing"] != json.loads(json.dumps(now)) and not renewal.stale_ok():
        raise RuntimeError(
            f"{path.name} is stale (the timing model changed): run `uv run python -m host.session.delivery`"
        )
    return js["spread"]


def lag_check(path: Path | None = None) -> dict:
    """{ball: tau (s)} of the ball lag product (host/session/balllag.py); RuntimeError when it is missing, has no provenance record, or is
    stale: its input files, or its terms (the fit's protocol, the balls, the drive) changed since it was made (source/provenance.py)."""
    path = paths.ASSETS / "ball_lag.json" if path is None else Path(path)
    if not path.is_file():
        raise RuntimeError(f"no {path.parent.name}/{path.name}: run `npm run lag`")
    prov = path.parent / "provenance.json"
    if "ball_lag.json" not in provenance.read(prov):
        raise RuntimeError(f"{path.parent.name}/{path.name} has no provenance record: run `npm run lag`")
    if not renewal.stale_ok():
        provenance.check("ball_lag.json", terms=provenance.terms_now("ball_lag.json"), path=prov)
    return json.loads(path.read_text())


def lag_code_moved() -> bool:
    """The code that fitted this checkout's ball lag changed since (the record's roots, followed through their imports). Not a part of
    lag_check: the hub would refuse Balance after any edit under the simulator. The fit takes about a minute, so repair() makes it again."""
    entry = provenance.read().get("ball_lag.json")
    return entry is not None and entry["code"] != provenance.code(entry["roots"])


def stale(xml: Path | None = None, delivery: bool | None = None) -> str | None:
    """None when a Plant on `xml` (default: the built assets' stewart XML) would load; else the one line the gate prints.
    `delivery`: judge the model's delivery JSON beside it too (default: only the built assets', where another model's xml has none)."""
    xml = Path(xml) if xml is not None else paths.ASSETS / "stewart.xml"
    if not xml.is_file():
        return (
            f"no built assets: {xml} missing. From your checkout run "
            '`jobdesk run --why "Restore generated assets" -- npm run bootstrap`'
        )
    try:
        signature = constrained(xml)[0]
    except RuntimeError as e:
        return f"stale assets (check: motion space, source/assetsfresh.py constrained): {e}"
    try:
        build_check(xml)
    except RuntimeError as e:
        return f"stale assets (check: build content hashes, source/provenance.py): {e}"
    try:
        display_check(xml.parent)
    except RuntimeError as e:
        return f"stale assets (check: display model, source/assetsfresh.py display_check; `npm run display`): {e}"
    if (
        xml.parent == paths.ASSETS or (xml.parent / "collision.npz").exists()
    ):  # (a peer's copy before its big files are fetched, assets-pull's step 1: not judged yet)
        try:
            collision_check(xml.parent)
        except RuntimeError as e:
            return f"stale assets ({STAMP_CHECK}): {e}"
    try:
        signature_check(xml, signature)
    except RuntimeError as e:
        return f"stale assets (check: motion space, source/assetsfresh.py signature_check): {e}"
    if xml.parent == paths.ASSETS if delivery is None else delivery:
        try:
            delivery_check(xml.parent / "delivery.json")
        except RuntimeError as e:
            return (
                "stale assets (check: delivery, host/machine/timing.py; "
                '`jobdesk run --why "Refresh delivery timing" -- npm run delivery`): '
                f"{e}"
            )
        try:
            lag_check(xml.parent / "ball_lag.json")
        except RuntimeError as e:
            return f"stale assets (check: ball lag, host/machine/balllag.py; `npm run lag`): {e}"
    return None


def report(path: Path | None = None) -> list[str]:
    """The provenance's stale lines."""
    return provenance.stale_lines(provenance.report(path))


def refusals(assets: Path | None = None) -> list[str]:
    """Every refusal, in the order a deploy reads them: the provenance's stale products, then the first check that refuses (the pair check
    is host/tools/assetspair.py: deployinfo.assets() must not load MuJoCo). `assets`: another directory of built assets, judged the same way
    against THIS checkout's inputs (tools/assets-pull.sh judges a peer's copy before it takes it); default: this checkout's own."""
    if assets is None:
        out = report()
        line = stale()
    else:
        assets = Path(assets)
        out = report(assets / "provenance.json")
        line = stale(assets / "stewart.xml", delivery=True)
    extra = [] if line is None else [line]
    return [*out, *extra]


def repair() -> list[str]:
    """remedy(), then, with nothing refused, the ball lag made again when its fit's code moved (lag_code_moved): the deployed hub balances
    with the lag its own code fits (#691)."""
    lines = remedy()
    if lines or not lag_code_moved():
        return lines
    print("ball lag: its fit's code changed, measuring it again", file=sys.stderr)
    subprocess.run(
        ["sh", "tools/lane.sh", "1", sys.executable, "-m", "host.session.balllag"], cwd=paths.ROOT, check=True
    )
    return refusals()


# (what a refusal line says of it, lane slots, the module that measures it again)
CHEAP = (("delivery.json", "4", "host.session.delivery"), ("ball_lag", "1", "host.session.balllag"))


def remedy(defer: bool = False) -> list[str]:
    """refusals(), after the one cheap remedy that fits: (1) the collision stamp is the only refusal: twin.restamp stamps collision.npz again with
    the current code (its key kept: the motion space's tables stay current); it refuses meshes that changed, which stay a refusal (`npm run build`).
    (2) every refusal is about a product one module measures again (CHEAP: the delivery table after a timing-model or firmware commit, ~3 min on a
    lane; the ball lag after a ball-set or fit commit, ~1 min): each stale one is made again, instead of the deploy's `--build-assets` (every one of
    the ten asset stages, ~1 h 40 min: the full rebuild is for stale meshes)."""
    lines = refusals()
    if any(_display(x) for x in lines):  # seconds, from the model already here: baked again, never left to a renewal
        subprocess.run([sys.executable, "-m", "twin.display"], cwd=paths.ROOT, check=True)
        lines = refusals()
    if _stamp_only(lines):
        from twin import (
            restamp,
        )  # lazy: twin.restamp assembles the whole model (cadquery, MuJoCo, coal); only the stamp-only remedy needs it

        try:
            restamp.main([])
        except ValueError as e:  # the meshes are not the file's: a rebuild, not a stamp
            return [*lines, str(e)]
        return refusals()
    if cheap(lines) and not defer:
        for name, lanes, module in CHEAP:  # delivery first: the lag fit runs Balance, which reads it
            if any(name in line for line in lines):
                subprocess.run(["sh", "tools/lane.sh", lanes, sys.executable, "-m", module], cwd=paths.ROOT, check=True)
        return refusals()
    return lines


def _display(line: str) -> bool:
    return "model_display.glb" in line or "model_preview.glb" in line


def _stamp_only(lines: list[str]) -> bool:
    return len(lines) == 1 and STAMP_CHECK in lines[0]


def cheap(lines: list[str]) -> bool:
    return bool(lines) and all(any(name in line for name, _, _ in CHEAP) for line in lines)


def beyond_repair(lines: list[str]) -> list[str]:
    """`lines` when repair() has no remedy for them (only a build does), none when it has one or nothing is refused."""
    left = [x for x in lines if not _display(x)]
    return [] if not left or _stamp_only(left) or cheap(left) else lines


def built() -> list[str]:
    """refusals() a build has to answer: none when only small tables are stale (the host that switches renews them: source/renewal.py)."""
    lines = refusals()
    return [] if cheap(lines) else lines


def prepare() -> list[str]:
    """repair() that measures nothing: stale small tables are left to a renewal, started here."""
    lines = remedy(defer=True)
    if cheap(lines) or (not lines and lag_code_moved()):
        renewal.start()
        print(f"{renewal.SAID}: {'; '.join(lines) or 'ball lag, its code moved'}")
        return []
    return lines


def switch(machine: str) -> list[str]:
    """What refuses a switch of a service of `machine` (its SP2_MACHINE): a SIM takes stale small tables with a warning, a REAL one does not."""
    lines = refusals()
    if not cheap(lines):
        return lines
    renewal.start()
    said = f"{renewal.SAID}: {'; '.join(lines)}"
    if renewal.kind_of(machine) == "emu":
        print(said)
        return []
    return [said, "a REAL service waits for it: switch again when it is done (<state>/logs/renew.log)"]


def run(check, ok: str) -> int:
    """The command's exit status and output for the refusals `check()` returns: one stderr line each and 1; none, `ok` on stdout and 0.
    A crash in `check` is a traceback and 2: not a stale product, so the callers must not tell a user to rebuild the assets for a bug."""
    try:
        lines = check()
    except Exception:  # noqa: BLE001 a crash is not a stale product (see above)
        traceback.print_exc()
        return 2
    for line in lines:
        print(line, file=sys.stderr)
    if lines:
        return 1
    print(ok)
    return 0


def main(argv: list[str] | None = None) -> int:
    """`[]`: judge this checkout's built assets; `[DIR]`: judge the directory DIR (tools/assets-pull.sh judges a peer's copy this way);
    `--repair`: judge this checkout's and remake what is cheap (the deploy's staged checkout: repair()); `--repairable DIR`: 0 when DIR is
    fresh or repair() would have a remedy for it (tools/assets-pull.sh --repairable: a copy worth taking before building)."""
    args = sys.argv[1:] if argv is None else argv
    if args == ["--repair", "--defer"]:
        return run(prepare, "fresh")
    if args == ["--built"]:
        return run(built, "fresh")
    if args[:1] == ["--switch"]:
        return run(lambda: switch("".join(args[1:])), "fresh")
    if args == ["--repair"]:
        return run(repair, "fresh")
    if args[:1] == ["--repairable"]:
        return run(lambda: beyond_repair(refusals(Path(args[1]))), "fresh, or one repair from it")
    if not args:
        return run(refusals, "fresh")
    assets = Path(args[0])
    return run(lambda: refusals(assets), "fresh")


if __name__ == "__main__":
    sys.exit(main())
