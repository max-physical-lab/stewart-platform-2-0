"""source/assetsfresh.py: the gate asks the plant's own refusals, names the check that refused and its command, and
never looks at mtimes. The three checks are replaced by stubs here: the real files are not touched."""

from typing import Any

import pytest

from core import paths
from source import assetsfresh, provenance, renewal
from space import signature


@pytest.fixture
def ok(monkeypatch):
    """Every check passes; each test then breaks one of them."""
    monkeypatch.setattr(assetsfresh, "constrained", lambda xml: ("sig", None, None))
    monkeypatch.setattr(signature, "assets_signature", lambda assets=paths.ASSETS: "sig")
    monkeypatch.setattr(provenance, "check", lambda product, path=None, **k: None)
    monkeypatch.setattr(
        provenance, "report", lambda path=None: ["rig.json          fresh abc (twin.build; `npm run build`)"]
    )
    monkeypatch.setattr(assetsfresh, "delivery_check", lambda path=None: 0.0)
    monkeypatch.setattr(assetsfresh, "lag_check", lambda path=None: {})
    monkeypatch.setattr(assetsfresh, "lag_code_moved", lambda: False)
    monkeypatch.setattr(assetsfresh, "collision_check", lambda assets: None)
    monkeypatch.setattr(assetsfresh, "display_check", lambda assets: None)


def test_fresh_passes(ok):
    assert assetsfresh.stale() is None


REFUSALS = {  # id: (what refuses, its message, the check the line names, the command it names)
    "motion space": ((assetsfresh, "constrained"), "stewart.xml is not constrained by assets/motion_space.json (old vs new): run `npm run space`",
                     "stale assets (check: motion space", "npm run space"),
    "build": ((provenance, "check"), "assets/build is stale (cad/hardware.json changed since abc made it): run `npm run assets`",
              "build content hashes", "npm run assets"),
    # a display model baked from another model GLB, or under other terms: the pages would draw what was never judged (#488)
    "display model": ((assetsfresh, "display_check"), "model_display.glb is stale (the model GLB changed since it was baked): run `npm run display`",
                      "stale assets (check: display model", "npm run display"),
    # a firmware commit makes the delivery JSON stale: the gate says so once (before, every plant test errored)
    "delivery": ((assetsfresh, "delivery_check"), "delivery.json is stale (the timing model changed): run `uv run python -m host.session.delivery`",
                 "stale assets (check: delivery", 'jobdesk run --why "Refresh delivery timing" -- npm run delivery'),
    # a missing or stale ball lag product refuses the delivery: the real path reads its lag from it and fits nothing (#293)
    "ball lag": ((assetsfresh, "lag_check"), "no assets/ball_lag.json: run `npm run lag`", "stale assets (check: ball lag", "npm run lag"),
}  # fmt: skip


@pytest.mark.parametrize(("broken", "message", "check", "command"), list(REFUSALS.values()), ids=list(REFUSALS))
def test_a_refusal_names_the_check_and_the_command(ok, monkeypatch, broken, message, check, command):
    def refuse(*a, **k):
        raise RuntimeError(message)

    monkeypatch.setattr(*broken, refuse)
    line = assetsfresh.stale() or ""
    assert check in line and command in line and line.startswith("stale assets (check: ") and "\n" not in line


def test_missing_assets_point_to_bootstrap_via_jobdesk(tmp_path):
    line = assetsfresh.stale(tmp_path / "stewart.xml") or ""
    assert line.startswith("no built assets:")
    assert 'jobdesk run --why "Restore generated assets" -- npm run bootstrap' in line


def test_repair_measures_delivery_again_when_it_is_the_only_stale_product(ok, monkeypatch):
    """A timing-model commit makes only the delivery table stale: --repair (the deploy's fresh_cmd) measures it on a lane (~3 min), where the deploy's
    hint was --build-assets (all ten stages, ~1 h 40 min). Any other stale product beside it stays a refusal and nothing is run."""
    calls = []
    state = {"stale": True}

    def run(cmd, **kw):
        calls.append(cmd)
        state["stale"] = False

    monkeypatch.setattr(assetsfresh.subprocess, "run", run)
    monkeypatch.setattr(
        assetsfresh,
        "refusals",
        lambda assets=None: (
            ["delivery.json stale: term firmware", "stale assets (check: delivery): delivery.json is stale"]
            if state["stale"]
            else []
        ),
    )
    assert assetsfresh.repair() == []
    assert len(calls) == 1 and calls[0][:3] == ["sh", "tools/lane.sh", "4"] and calls[0][-1] == "host.session.delivery"

    state["stale"] = True
    calls.clear()
    monkeypatch.setattr(
        assetsfresh,
        "refusals",
        lambda assets=None: ["delivery.json stale: term firmware", "rig.json stale (twin.build)"],
    )
    assert len(assetsfresh.repair()) == 2 and calls == []


def test_repair_measures_both_cheap_products_when_both_are_stale(ok, monkeypatch):
    """A firmware commit beside a ball-set commit (2026-12-13): delivery and ball lag are both stale, so both are measured, delivery first."""
    calls = []
    lines = [
        "ball_lag.json stale: term balls",
        "delivery.json stale: term firmware",
        "stale assets (check: delivery): delivery.json is stale",
    ]
    monkeypatch.setattr(assetsfresh.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(assetsfresh, "refusals", lambda assets=None: [] if len(calls) == 2 else lines)
    monkeypatch.setattr(assetsfresh, "lag_code_moved", lambda: False)
    assert assetsfresh.repair() == []
    assert [c[-1] for c in calls] == ["host.session.delivery", "host.session.balllag"]


def test_repair_fits_the_ball_lag_again_when_its_code_moved(ok, monkeypatch):
    """The judge does not read the fit's code, so a deploy makes the lag again itself (#691); not beside another refusal."""
    calls = []
    monkeypatch.setattr(assetsfresh.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(assetsfresh, "report", lambda assets=None: [])
    monkeypatch.setattr(assetsfresh, "lag_code_moved", lambda: True)
    assert assetsfresh.repair() == []
    assert len(calls) == 1 and calls[0][-1] == "host.session.balllag"

    calls.clear()
    monkeypatch.setattr(assetsfresh, "report", lambda assets=None: ["rig.json stale (twin.build)"])
    assert len(assetsfresh.repair()) == 1 and calls == []


def test_the_lags_code_is_read_from_its_record(monkeypatch):
    entry = {"roots": ["host/session/balllag.py"], "code": "made-with"}
    monkeypatch.setattr(provenance, "read", lambda path=None: {"ball_lag.json": entry})
    monkeypatch.setattr(provenance, "code", lambda roots: "made-with")
    assert not assetsfresh.lag_code_moved()
    monkeypatch.setattr(provenance, "code", lambda roots: "edited")
    assert assetsfresh.lag_code_moved()
    monkeypatch.setattr(provenance, "read", lambda path=None: {})  # no record: lag_check refuses it
    assert not assetsfresh.lag_code_moved()


def _npz(tmp_path, stamp):
    """A collision.npz beside a model glb, carrying `stamp` (None: no stamp member)."""
    import numpy as np

    (tmp_path / "model.glb").write_bytes(b"glb bytes")
    members: dict[str, Any] = {"x": np.zeros(1)} | ({} if stamp is None else {"stamp": np.array(stamp)})
    np.savez_compressed(tmp_path / "collision.npz", **members)
    return tmp_path


def test_the_collision_stamp_is_judged_by_the_function_a_session_open_refuses_with(tmp_path):
    """#467: a stamp-only change (the generator's code) used to deploy 'live' while every session was refused: the deploy's check is now the
    session open's own judgement (twin/tessellation.py stamp_problem, whose text space/scene.py raises)."""
    from twin.tessellation import collision_stamp

    good = _npz(tmp_path, collision_stamp(tmp_path / "model.glb") if (tmp_path / "model.glb").exists() else "x")
    good = _npz(tmp_path, collision_stamp(good / "model.glb"))
    assetsfresh.collision_check(good)  # current: no refusal
    for stamp in ("0000-old-stamp", None):
        _npz(tmp_path, stamp)
        with pytest.raises(RuntimeError, match=r"collision\.npz is stale.*twin\.restamp"):
            assetsfresh.collision_check(tmp_path)
    (tmp_path / "collision.npz").unlink()
    with pytest.raises(RuntimeError, match="no .*collision.npz"):
        assetsfresh.collision_check(tmp_path)


def test_a_stale_collision_stamp_refuses_the_assets_naming_its_check(ok, monkeypatch):
    def refuse(assets):
        raise RuntimeError(
            "collision.npz is stale (another build of model.glb, or its generator changed): npm run build, or uv run python -m twin.restamp"
        )

    monkeypatch.setattr(assetsfresh, "collision_check", refuse)
    line = assetsfresh.stale() or ""
    assert line.startswith("stale assets (check: collision stamp") and "twin.restamp" in line and "\n" not in line


def test_repair_stamps_again_only_when_the_stamp_is_the_one_refusal(ok, monkeypatch):
    """--repair (the deploy's fresh_cmd): twin.restamp runs when the collision stamp is the only refusal, and the answer is the one after it;
    other refusals (or meshes that changed: restamp refuses them) stay refusals and nothing is stamped."""
    from twin import restamp

    state = {"stale": True, "restamps": 0}

    def check(assets):
        if state["stale"]:
            raise RuntimeError("collision.npz is stale: twin.restamp")

    def fake_restamp(argv):
        state["restamps"] += 1
        state["stale"] = False

    monkeypatch.setattr(assetsfresh, "collision_check", check)
    monkeypatch.setattr(restamp, "main", fake_restamp)
    monkeypatch.setattr(assetsfresh, "report", lambda path=None: [])
    assert assetsfresh.repair() == [] and state["restamps"] == 1
    assert assetsfresh.repair() == [] and state["restamps"] == 1  # fresh: nothing to do

    state.update(stale=True, restamps=0)  # another refusal beside it: not a stamp-only change
    monkeypatch.setattr(assetsfresh, "report", lambda path=None: ["rig.json stale (twin.build)"])
    assert len(assetsfresh.repair()) == 2 and state["restamps"] == 0

    monkeypatch.setattr(
        assetsfresh, "report", lambda path=None: []
    )  # the meshes changed: restamp refuses, the refusal is the answer
    monkeypatch.setattr(
        restamp,
        "main",
        lambda argv: (_ for _ in ()).throw(
            ValueError("restamp: V differs from collision.npz's: the meshes changed, npm run build")
        ),
    )
    out = assetsfresh.repair()
    assert len(out) == 2 and "npm run build" in out[1]


def test_the_runtime_order_is_kept(ok, monkeypatch):
    """The motion space is read first, then the build."""
    seen = []
    monkeypatch.setattr(assetsfresh, "constrained", lambda xml: (seen.append("space"), ("sig", None, None))[1])
    monkeypatch.setattr(provenance, "check", lambda product, path=None, **k: seen.append("build"))
    assetsfresh.stale()
    assert seen == ["space", "build"]


def test_cli_exit_status_and_one_line(ok, monkeypatch, capsys):
    monkeypatch.setattr(
        assetsfresh, "constrained", lambda xml: (_ for _ in ()).throw(RuntimeError("stale: run `npm run space`"))
    )
    assert assetsfresh.main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("stale assets") and err.count("\n") == 1 and "npm run space" in err


def test_a_drifted_motion_space_signature_refuses_in_the_gate_and_the_plant_alike(ok, monkeypatch, tmp_path, capsys):
    """The rig, catalog or joint tables moved on since motion_space JSON was computed: the push gate's main() exits 1 with the line the
    Plant's admit() raises (plant/fresh.py), so both ask the same judgement."""
    from plant.fresh import admit

    xml = tmp_path / "stewart.xml"
    xml.write_text("<mujoco/>")
    monkeypatch.setattr(paths, "ASSETS", tmp_path)
    monkeypatch.setattr(signature, "assets_signature", lambda assets=paths.ASSETS: "drifted-now")
    with pytest.raises(RuntimeError) as plant_refusal:
        admit(xml)
    assert assetsfresh.main([]) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and str(plant_refusal.value) in err and "npm run space" in err


def test_the_built_model_loader_refuses_with_the_judges_line(monkeypatch, tmp_path):
    """tests/built.py: a test that loads the built model fails with the judge's line instead of loading a stale model; a fresh judge
    lets it load. The judge's answer is remembered per process, so the cache is cleared around the stub."""
    from tests import built

    (tmp_path / "stewart.xml").write_text("<mujoco/>")
    monkeypatch.setattr(built, "ASSETS", tmp_path)
    try:
        asked = []
        monkeypatch.setattr(
            assetsfresh,
            "stale",
            lambda *a, **k: asked.append((a, k)) or "stale assets (check: motion space): run `npm run space`",
        )
        built.judged.cache_clear()
        with pytest.raises(pytest.fail.Exception, match="npm run space"):
            built.model_path()
        assert asked == [
            ((tmp_path.resolve() / "stewart.xml",), {"delivery": False})
        ]  # the directory it loads from, the Plant's checks
        monkeypatch.setattr(assetsfresh, "stale", lambda *a, **k: None)
        built.judged.cache_clear()
        assert built.model_path() == tmp_path / "stewart.xml"
    finally:
        built.judged.cache_clear()


def test_a_stale_rig_refuses_with_the_judges_line_where_a_test_loads_it_and_where_a_daemon_would_read_it(
    monkeypatch, tmp_path
):
    """#1473: the rig JSON is made by the same build as the model (provenance "build"), so the judge that refuses a stale model refuses a stale rig
    too: where a test loads it (tests/built.py) and at the daemon launch every rtcore test goes through (tests/rtstub.py sp2_daemon_binary),
    which reads the rig as the daemon's --rig. A fresh judge lets both through."""
    from hwc.motor.daemonbin import Binary
    from tests import built, rtstub

    (tmp_path / "stewart.xml").write_text("<mujoco/>")
    (tmp_path / "rig.json").write_text("{}")
    monkeypatch.setattr(built, "ASSETS", tmp_path)
    monkeypatch.setattr(
        rtstub.rtenv, "binary", lambda: Binary(source="env", path=tmp_path / "sp2-daemon", present=True)
    )
    try:
        monkeypatch.setattr(
            assetsfresh, "stale", lambda *a, **k: "stale assets (check: build content hashes): run `npm run build`"
        )
        built.judged.cache_clear()
        with pytest.raises(pytest.fail.Exception, match="npm run build"):
            built.rig_path()
        with pytest.raises(pytest.fail.Exception, match="npm run build"):
            rtstub.sp2_daemon_binary()
        monkeypatch.setattr(assetsfresh, "stale", lambda *a, **k: None)
        built.judged.cache_clear()
        assert built.rig_path() == tmp_path / "rig.json"
        assert rtstub.sp2_daemon_binary() == tmp_path / "sp2-daemon"
    finally:
        built.judged.cache_clear()


def test_cli_repairable_accepts_what_repair_can_remedy_and_nothing_more(monkeypatch, tmp_path, capsys):
    """#915: `--repairable DIR` says which copies a repair alone would make fresh: the cheap products and the lone collision stamp."""
    lag = "ball_lag.json      stale: term x (`npm run lag`)"
    stamp = f"stale assets ({assetsfresh.STAMP_CHECK}): old code"
    delivery = "stale assets (check: delivery): assets/delivery.json is old"
    space = "stale assets (check: motion space): assets/motion_space.json is not the space"
    for lines, rc in (
        ([], 0),
        (["delivery.json      stale: term firmware", delivery, lag], 0),
        ([stamp], 0),
        ([space], 1),
        ([delivery, space], 1),
        ([stamp, delivery], 1),
    ):
        monkeypatch.setattr(assetsfresh, "refusals", lambda assets, lines=lines: list(lines))
        assert assetsfresh.main(["--repairable", str(tmp_path)]) == rc, lines
    capsys.readouterr()


def test_cli_fresh_is_zero(ok, capsys):
    assert assetsfresh.main([]) == 0 and capsys.readouterr().err == ""


def test_cli_refuses_a_stale_provenance_product_even_when_the_push_gate_passes(ok, monkeypatch, capsys):
    """The deploy and the harvest judge freshness with this one main(): a product provenance calls stale is refused here, with the checks passing."""
    monkeypatch.setattr(
        provenance, "report", lambda path=None: ["motion_space.json  stale: rig.json abc (space; `npm run space`)"]
    )
    assert assetsfresh.main([]) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "motion_space.json  stale: rig.json" in err and "npm run space" in err


def test_cli_a_crashed_check_exits_2_not_1(ok, monkeypatch, capsys):
    """A crash of the judge is not a stale product: exit 2 with the traceback, so the deploy and the harvest do not ask for a rebuild."""
    monkeypatch.setattr(
        assetsfresh, "constrained", lambda xml: (_ for _ in ()).throw(ValueError("boom: not a RuntimeError"))
    )
    assert assetsfresh.main([]) == 2
    err = capsys.readouterr().err
    assert "ValueError: boom" in err
    assert not any(line.startswith("stale assets") or "npm run" in line for line in err.splitlines()), err


def test_a_copy_without_its_collision_meshes_or_their_key_is_refused_not_a_crash(tmp_path):
    """The signature takes the judged directory's own collision.npz key: a directory without one, or with one stored before keys were,
    is a refusal with what to run (RuntimeError, which stale() turns into its one line), never an OSError or ValueError out of the judge."""
    import numpy as np

    from space import terms

    assert terms.SLACK  # the signature holds the meshes' key (space/limits.py slacked)
    for f in signature.INPUTS:
        (tmp_path / f).write_text("{}")
    with pytest.raises(RuntimeError, match="no .*collision.npz: run `npm run assets`"):
        signature.assets_signature(tmp_path)
    np.savez(tmp_path / "collision.npz", v=np.zeros(1))
    with pytest.raises(RuntimeError, match="has no key"):
        signature.assets_signature(tmp_path)
    whole = (tmp_path / "collision.npz").read_bytes()
    for bad in (b"", whole[: len(whole) // 2], b"not a zip at all"):  # empty, cut short, garbage
        (tmp_path / "collision.npz").write_bytes(bad)
        with pytest.raises(RuntimeError, match="collision.npz is unreadable .*: run `npm run assets`"):
            signature.assets_signature(tmp_path)
    # a corrupt byte inside the key's compressed member, the zip directory intact: zlib.error or a CRC refusal from the read, the same refusal
    import zipfile

    from space import scene

    np.savez_compressed(tmp_path / "collision.npz", key=np.array("k" * 4000))
    good = bytearray((tmp_path / "collision.npz").read_bytes())
    info = zipfile.ZipFile(tmp_path / "collision.npz").getinfo("key.npy")
    h = info.header_offset  # the member's local header: 30 bytes, then its name and extra field, then its data
    data = h + 30 + int.from_bytes(good[h + 26 : h + 28], "little") + int.from_bytes(good[h + 28 : h + 30], "little")
    refused = 0
    for at in range(data, data + info.compress_size):
        bad = bytearray(good)
        bad[at] ^= 0xFF
        (tmp_path / "collision.npz").write_bytes(bytes(bad))
        scene.load_key.cache_clear()  # (the key is remembered per path, mtime and size: a rewrite is read again)
        try:
            scene.mesh_key(tmp_path)
        except Exception:  # a flip that breaks the member's decode: the judge refuses it with the fix
            refused += 1
            with pytest.raises(RuntimeError, match="collision.npz is unreadable .*: run `npm run assets`"):
                signature.assets_signature(tmp_path)
    assert refused, "no flipped byte of the member broke its decode: the case is not exercised"


def test_the_delivery_stamp_hashes_the_port_that_sets_the_real_timing():
    """The real board's frame timing is set by the port (hwc/motor/hal: hal_core.c frame_end, hal_can.c bit timing), not only the core."""
    from host.machine.timing import timing
    from hwc.motor.fwcfg import CORE

    port = {provenance.code_token(CORE.parent / "hal" / name) for name in ("hal_core.c", "hal_can.c")}
    assert port <= set(timing()["firmware"])


def test_the_code_token_is_what_the_compiler_reads(tmp_path):
    """A comment, spacing or the file's name stales no measurement; a constant does."""

    def token(name: str, text: str) -> str:
        (tmp_path / name).write_text(text)
        return provenance.code_token(tmp_path / name)

    was = token("a.c", "#define N 5 // steps\nint n = N;\n")
    assert token("moved.c", "/* another word */\n#define   N 5\n\n    int n = N;\n") == was
    assert token("b.c", "#define N 6 // steps\nint n = N;\n") != was


STALE = ["delivery.json is stale (the timing model changed)"]


@pytest.mark.parametrize(
    ("machine", "lines", "refused", "renews"),
    [("", STALE, False, True), ("emu", STALE, False, True), ("real:/dev/x", STALE, True, True),
     ("emu", ["motion space is stale"], True, False), ("emu", [], False, False)],
)  # fmt: skip
def test_only_a_simulated_service_switches_on_a_stale_table(monkeypatch, machine, lines, refused, renews):
    started: list[int] = []
    monkeypatch.setattr(assetsfresh, "refusals", lambda: list(lines))
    monkeypatch.setattr(renewal, "start", lambda: started.append(1))
    assert bool(assetsfresh.switch(machine)) is refused
    assert bool(started) is renews


def test_a_prepare_measures_nothing_and_leaves_stale_tables_to_the_renewal(monkeypatch):
    started: list[int] = []
    monkeypatch.setattr(assetsfresh, "refusals", lambda: list(STALE))
    monkeypatch.setattr(assetsfresh.subprocess, "run", lambda *a, **k: pytest.fail("measured in the prepare"))
    monkeypatch.setattr(renewal, "start", lambda: started.append(1))
    assert assetsfresh.prepare() == [] and started == [1]


def test_a_missing_preview_is_baked_again_before_anything_else_is_judged(monkeypatch):
    said = iter([["no assets/model_preview.glb: run `npm run display`"], []])
    ran: list[list[str]] = []
    monkeypatch.setattr(assetsfresh, "refusals", lambda: next(said))
    monkeypatch.setattr(assetsfresh.subprocess, "run", lambda cmd, **k: ran.append(cmd[1:]))
    assert assetsfresh.remedy(defer=True) == [] and ran == [["-m", "twin.display"]]
    assert assetsfresh.beyond_repair(["no assets/model_preview.glb: run `npm run display`"]) == []


def test_only_an_emulator_hub_reads_a_stale_delivery_table(tmp_path, monkeypatch):
    (tmp_path / "delivery.json").write_text('{"timing": {}, "spread": 0.002}')
    monkeypatch.setattr(provenance, "terms_now", lambda *a, **k: {"rate": 1})
    monkeypatch.setenv(renewal.STALE_OK, "1")  # (restored after the test)
    renewal.allow_stale("emu")
    assert assetsfresh.delivery_check(tmp_path / "delivery.json") == 0.002
    renewal.allow_stale("real")
    with pytest.raises(RuntimeError, match="stale"):
        assetsfresh.delivery_check(tmp_path / "delivery.json")


def test_the_delivery_terms_are_read_from_the_judged_directory(tmp_path):
    """#166: a peer's copy is judged by its own stewart and rig (timing(assets)), not this checkout's: the judged directory's
    files are the ones the terms hash."""
    from host.machine import timing as timing_mod

    for name in ("stewart.xml", "rig.json"):
        (tmp_path / name).write_text('{"name": "%s"}\n' % name)  # (the rig is read as JSON: #948)
    t = timing_mod.timing(tmp_path)
    assert t["files"]["web/assets/rig.json"] == provenance.content(
        tmp_path / "rig.json"
    )  # (the rig as physics reads it, #948)
    now = provenance.terms_now("delivery.json", tmp_path)
    assert now is not None and now["files"]["web/assets/stewart.xml"] == provenance.sha(tmp_path / "stewart.xml")


def test_the_files_assets_pull_judges_first_are_all_the_judge_reads(tmp_path):
    """tools/assets-pull.sh judges a peer's copy from a few fetched files (its step 1) before taking the rest: the judge's verdict on those
    files alone is its verdict on the whole built assets. A product the judge reads but step 1 does not fetch (the ball lag, #293) made
    every fresh copy read as stale."""
    import re
    import shutil

    if not (paths.ASSETS / "stewart.xml").is_file():
        pytest.fail(f"{paths.ASSETS / 'stewart.xml'} missing: run `npm run assets` first")
    script = (paths.ROOT / "tools" / "assets-pull.sh").read_text()
    m = re.search(r"^LEAF='\$\(for f in ([^;]+); do", script, re.M)  # (step 1's part, `fetch <from> leaf`)
    assert m, "assets-pull.sh step 1's file list not found"
    leaf = tmp_path / "web" / "assets"
    leaf.mkdir(parents=True)
    for name in m.group(1).split():
        if (paths.ASSETS / name).exists():
            shutil.copy(paths.ASSETS / name, leaf / name)
    assert assetsfresh.stale(leaf / "stewart.xml", delivery=True) == assetsfresh.stale(
        paths.ASSETS / "stewart.xml", delivery=True
    )
