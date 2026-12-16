"""The pages' geometry questions (host/tools/inspect.py over space/report.py,
space/heat.py): what the pages draw comes back from the host, and a wrong
question is the page's fault (400), not the host's."""

import asyncio
import base64
import json

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.server import make_app
from space.heat import FADE, Heat
from space.report import Inspector
from space.terms import CLEAR

CLASH = [
    0,
    0,
    -60,
    0,
    0,
    55,
]  # the even legs: clamps and rod end plates × the moving plate, mount plates × rod-yoke clamps; rod end plates 1.26 mm off it;
# the counts below are the built CAD's: re-read them off the report after a CAD change.


@pytest.fixture(scope="module")
def ins():
    return Inspector()


def test_a_report_names_its_findings_and_where_they_are(ins):
    zero = ins.report([0] * 6)
    assert zero["ok"] and zero["collisions"] == [] and zero["minClearance"] is None  # nothing within the margin
    rep = ins.report(CLASH)
    pairs = {(c["a"], c["b"]) for c in rep["collisions"]}
    assert len(rep["collisions"]) == 9 and ("legs/leg_0/mount/plate_lower", "legs/leg_0/rod_yoke/clamp_a") in pairs
    assert (
        rep["minClearance"] == 0
        and {c["kind"] for c in rep["collisions"]} == {"self", "leg-plate"}
        and all(len(c["at"]) == 3 for c in rep["collisions"])
    )
    assert [round(n["d"], 2) for n in rep["near"]] == [1.26] * 3
    named = {x for c in rep["collisions"] + rep["near"] for x in (c["a"], c["b"])}
    assert {ins.id_of[n] for n in named} == set(rep["place"])  # every part it names is placed, by catalog id
    assert all(len(p["R"]) == 9 and len(p["t"]) == 3 for p in rep["place"].values())
    json.dumps(rep, allow_nan=False)
    far = ins.report([0, 0, 400, 0, 0, 0])
    assert not far["ok"] and far["unreachable"]


def test_a_joint_turned_alone_meets_what_its_table_stops_it_at(ins):
    rep = ins.joint(0, "R1", -90)
    assert {(c["a"], c["b"]) for c in rep["collisions"]} >= {
        ("legs/leg_0/crank_yoke/clamp_a", "legs/leg_0/rod/end_plate_a")
    }
    assert not ins.joint(0, "R1", 0)["collisions"]
    assert len(rep["state"]) == len(ins.C.placement.slot)  # the page draws every part where it is
    with pytest.raises(ValueError, match="unknown joint"):
        ins.joint(0, "R9", 0)


def test_the_heat_field_is_the_parts_signed_distances_near_what_they_meet(ins):
    out = Heat(ins).field(CLASH)
    h = out["heat"]
    assert h["fade"] == FADE and h["clear"] == CLEAR and h["facets"] > 10_000 and len(h["parts"]) == 16
    for p in h["parts"]:
        pos, d = (np.frombuffer(base64.b64decode(p[k]), np.float32) for k in ("pos", "d"))
        assert len(pos) == 9 * len(d) // 3 and p["id"] in out["place"]  # 3 corners a facet, a distance each
    d = np.concatenate([np.frombuffer(base64.b64decode(p["d"]), np.float32) for p in h["parts"]])
    assert d.min() < 0 < d.max()  # inside a partner somewhere, clear somewhere


def test_the_routes_answer_this_computers_pages_and_refuse_bad_questions():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            hello = await (await c.get("/api/inspect")).json()
            assert hello["margin"] == 1.5 and hello["limits"]
            rep = await (await c.post("/api/report", json={"pose": [0] * 6})).json()
            assert rep["ok"] and rep["minClearance"] is None
            bad = [
                ("report", {"pose": [0] * 5}),
                ("report", {"pose": "zero"}),
                ("heat", [0] * 6),
                ("joint", {"leg": 0, "joint": "R1"}),
                ("joint", {"leg": 0, "joint": "R9", "qDeg": 0}),
            ]
            bad += [("joint", {"leg": leg, "joint": "R1", "qDeg": 0}) for leg in (True, 1.5, "1", 6, -1)]
            for what, body in bad:
                r = await c.post(f"/api/{what}", json=body)
                assert r.status == 400 and "error" in await r.json()
            r = await c.post("/api/report", data='{"pose": [NaN, 0, 0, 0, 0, 0]}')
            assert r.status == 400
            r = await c.post("/api/report", json={"pose": [0] * 6}, headers={"Origin": "http://evil.example"})
            assert r.status == 403

    asyncio.run(go())


def test_the_inspector_is_built_anew_from_new_build_products(monkeypatch):
    import space.scene
    from host.tools.inspectchild import Answers

    a = Answers()
    monkeypatch.setattr(space.scene, "stamp", lambda: ("a",))
    i1, _ = a._get()
    assert a._get()[0] is i1
    monkeypatch.setattr(space.scene, "stamp", lambda: ("b",))  # npm run build meanwhile
    i2, _ = a._get()
    assert i2 is not i1 and i2.scene is not i1.scene  # the scene read anew, not the process's cached one


def test_a_failure_of_the_host_is_told_to_the_page(monkeypatch):
    from host.tools.inspect import Remote

    def boom(self, what, body):
        raise RuntimeError("the collider broke")

    monkeypatch.setattr(Remote, "ask", boom)

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.post("/api/report", json={"pose": [0] * 6})
            assert r.status == 500 and (await r.json())["error"] == "RuntimeError: the collider broke"

    asyncio.run(go())


def test_the_stamp_changes_with_a_swapped_directory_and_a_rewritten_file(tmp_path):
    import os

    from space.scene import stamp

    (tmp_path / "meshes").mkdir()
    (tmp_path / "rig.json").write_text("{}")
    s0 = stamp(tmp_path)
    (tmp_path / "new").mkdir()
    os.replace(tmp_path / "new", tmp_path / "meshes")  # npm run build: a staged directory swapped in
    s1 = stamp(tmp_path)
    os.utime(tmp_path / "rig.json", ns=(1, 1))  # rewritten in place (npm run space)
    assert len({s0, s1, stamp(tmp_path)}) == 3 and stamp(tmp_path / "none") == ()


def test_questions_are_answered_in_a_process_of_their_own():
    """coal holds the GIL through a query: on a thread of the server every slider release's
    collision check slowed the live session's thread (30–115 ms, ~1 s the first)."""
    import os

    from host.tools.inspect import INSPECTOR

    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.post("/api/report", json={"pose": [0, 0, 0]})
            assert r.status == 400 and "pose" in (await r.json())["error"]  # refused there, the page's
            r = await c.post("/api/report", json={"pose": CLASH})
            assert r.status == 200 and len((await r.json())["collisions"]) == 9
            w = c.app[INSPECTOR].worker
            assert w is not None and w.proc is not None
            assert w.proc.pid != os.getpid() and w.proc.is_alive()

    asyncio.run(go())


def test_a_geometry_question_reaches_the_worker_through_the_module_name(monkeypatch):
    """Every Remote.ask names `Worker` at run time: the name must be bound at the module's top (the TYPE_CHECKING-only import failed each one)."""
    from concurrent.futures import Future

    import host.tools.inspect as mod

    class FakeWorker:
        def __init__(self, factory, idle=None):
            self.factory, self.idle = factory, idle

        def call(self, verb, what, body):  # (Remote.ask: the worker's "ask", then the question and its body)
            f: Future = Future()
            f.set_result({"ok": {"asked": what, "body": body}})
            return f

    monkeypatch.setattr(mod, "Worker", FakeWorker, raising=True)
    assert mod.Remote().ask("joint", {"x": 1}) == {"asked": "joint", "body": {"x": 1}}


def test_the_answer_body_is_json_dumps_byte_for_byte_though_written_in_pieces():
    """The handler's body (host/tools/inspect.py encode) equals json.dumps's, byte for byte: a heat answer's base64 is megabytes, written BIG
    characters at a time, and the escapes that fall on a piece's edge are the whole's."""
    from host.tools import inspect as I

    big = 'a"\\é+/=' * I.BIG  # escapes at every piece edge (the unit is 7 characters; BIG is not a multiple of it)
    for case in (
        {"pos": big, "d": "", "n": [1, "q", big]},
        [big],
        {"k": {"n": 1}, "m": [1, "q"]},
        {"x": None, "y": True, 3: "z"},
    ):
        assert I.encode(case) == json.dumps(case, allow_nan=False).encode()
