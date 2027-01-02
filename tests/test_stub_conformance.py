"""The shared stand-ins (tests/livestub.py) follow the product classes they stand for: the product is the one source.

A stand-in is built by its class's own constructor, so a field or method the product adds is on it in the same commit (#961 was a hand-written
Host that lacked a field the recording had begun to read). What can still drift is the other way, a name the product renamed or removed that
a stand-in or a test still sets: that is read from the source. No built assets are read, so lint's ratchets stage runs this."""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

from hwc.serve.machine import end
from hwc.serve.machine.live import Live
from hwc.serve.machine.runner import Runner
from hwc.motor.daemonmachine import DaemonMachine
from tests import livestub

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tests/*.py",)
LIVE = ("host/served/reallive.py", "RealLive")
STUBS = {  # builder in tests/livestub.py -> the product file and class it stands for
    "live_stub": LIVE,
    "real_live": LIVE,
    "double_live": LIVE,
    "power_live": LIVE,
    "session_stub": ("host/served/realsession.py", "Session"),
    "runner_stub": ("host/served/rtrun.py", "RtRunner"),
    "rt_runner_stub": ("host/served/rtrun.py", "RtRunner"),
    "host_stub": ("host/session/host.py", "Host"),
    "resting_machine": ("host/rtclient/machine.py", "RtMachine"),
}
SHARED = {"RealLive": Live, "SessionEnd": end.SessionEnd, "RtMachine": DaemonMachine, "RtRunner": Runner}
OTHERS = {
    "admitted",
    "snapshot_of",
    "stops_for",
    "started",
    "LeaseStub",
}  # no product class of this repo behind them (LeaseStub: hwc's Lease)
RECORDS = {
    "session_stub": {"started", "sent", "logged"}
}  # a test's own records, hung on the stand-in and read back by the test


def _tree(path: str) -> ast.Module:
    return ast.parse((ROOT / path).read_text(encoding="utf-8"), filename=path)


def class_def(path: str, name: str) -> ast.ClassDef:
    return next(n for n in _tree(path).body if isinstance(n, ast.ClassDef) and n.name == name)


def _self_stores(node: ast.AST) -> set[str]:
    return {
        n.attr
        for n in ast.walk(node)
        if isinstance(n, ast.Attribute)
        and isinstance(n.ctx, ast.Store)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
    }


def _class_names(cls: ast.ClassDef) -> set[str]:
    """What the class body itself defines: methods, properties and class attributes."""
    names = {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
    names |= {
        n.target.id
        for n in cls.body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None
    }
    return names | {t.id for n in cls.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}


def surface_of(path: str, name: str) -> set[str]:
    cls = class_def(path, name)
    names = _class_names(cls) | _self_stores(cls)
    if name in SHARED:
        base = _shared_def(name)
        names |= _class_names(base) | _self_stores(base)
    return names


def _shared_def(name: str) -> ast.ClassDef:
    """The base of a product class (hwc.serve.machine's, or the daemon machine), whose names it has, read from that source the same way."""
    base = SHARED[name]
    return class_def(str(inspect.getsourcefile(base)), base.__name__)


def _init_stores(cls: ast.ClassDef) -> set[str]:
    init = next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
    return _self_stores(init) if init else set()


def _fresh(path: str, name: str) -> set[str]:
    """The names a newly constructed object has."""
    cls = class_def(path, name)
    names = _class_names(cls) | _init_stores(cls)
    if name in SHARED:
        base = _shared_def(name)
        names |= _class_names(base) | _init_stores(base)
    return names


def _builders() -> dict[str, ast.FunctionDef]:
    return {n.name: n for n in _tree("tests/livestub.py").body if isinstance(n, ast.FunctionDef) and n.name in STUBS}


def _unknown(tree: ast.AST, surfaces: dict[str, set[str]], own: dict[str, set[str]]) -> list[str]:
    """`line builder.name` for every keyword a call passes to a stand-in that neither its class nor the builder's parameters have."""
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in surfaces:
            builder = node.func.id
            known = surfaces[builder] | own[builder] | RECORDS.get(builder, set())
            bad += [
                f"{node.lineno} {builder}.{k.arg}" for k in node.keywords if k.arg is not None and k.arg not in known
            ]
    return bad


def _params(f: ast.FunctionDef) -> set[str]:
    return {a.arg for a in [*f.args.args, *f.args.kwonlyargs]}


def test_every_shared_stand_in_is_mapped_to_its_class() -> None:
    public = {n.name for n in _tree("tests/livestub.py").body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    assert public == set(STUBS) | OTHERS, (
        "map a new stand-in of tests/livestub.py to the product class it stands for (STUBS)"
    )


def test_a_stand_in_is_built_by_its_class() -> None:
    builders = _builders()
    reaches = {
        name: {
            n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(f) if isinstance(n, (ast.Name, ast.Attribute))
        }
        for name, f in builders.items()
    }
    built = {
        name for name, used in reaches.items() if STUBS[name][1] in used or "MachineStub" in used
    }  # (MachineStub is a RealMachine)
    built |= {name for name, used in reaches.items() if used & built}  # (live_stub and power_live build on double_live)
    assert built == set(STUBS), (
        f"not built from the product class (a hand-written shape drifts): {sorted(set(STUBS) - built)}"
    )


def test_no_stand_in_carries_a_name_its_class_does_not_have() -> None:
    surfaces = {name: surface_of(*where) for name, where in STUBS.items()}
    own = {name: _params(f) for name, f in _builders().items()}
    bad = {
        p.name: b
        for p in sorted((ROOT / "tests").glob("*.py"))
        if (b := _unknown(ast.parse(p.read_text(encoding="utf-8")), surfaces, own))
    }
    assert not bad, f"the product has no such field or method (renamed or removed): {bad}"
    for name, f in _builders().items():  # (and the builder's own defaults)
        keys = {
            k.value
            for d in ast.walk(f)
            if isinstance(d, ast.Dict)
            for k in d.keys
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        unknown = keys - surfaces[name] - set(livestub.END_METHODS)
        assert not unknown, f"{name} defaults names its class does not have: {sorted(unknown)}"


def test_the_session_end_overrides_name_its_methods() -> None:
    """double_live forwards these `body` overrides to the live's SessionEnd (host/served/realend.py), by the method's name there."""
    gone = set(livestub.END_METHODS.values()) - surface_of("host/served/realend.py", "SessionEnd")
    assert not gone, f"SessionEnd has no such method: {sorted(gone)}"


def test_a_stand_in_has_every_field_of_a_new_object() -> None:
    """(host_stub is left to the constructor check above: a Host reads the built rig.)"""
    made = {
        "live_stub": livestub.live_stub(),
        "real_live": livestub.real_live(None, lambda m: None),
        "double_live": livestub.double_live(lambda m: None),
        "session_stub": livestub.session_stub(),
        "runner_stub": livestub.runner_stub(),
    }
    missing = {name: sorted(_fresh(*STUBS[name]) - set(dir(stub))) for name, stub in made.items()}
    assert not any(missing.values()), missing


MACHINE = STUBS["resting_machine"]
# Zero-argument methods that read the link but are not facts a double answers: `open` starts the daemon (it acts on the link).
NOT_FACTS = {"open"}


def _methods(cls: ast.ClassDef) -> dict[str, ast.FunctionDef]:
    return {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}


def _machine_methods() -> dict[str, ast.FunctionDef]:
    """The real machine's methods, its base's included."""
    return {**_methods(_shared_def("RtMachine")), **_methods(class_def(*MACHINE))}


def _decorated(f: ast.FunctionDef, name: str) -> bool:
    return any(isinstance(d, ast.Name) and d.id == name for d in f.decorator_list)


def _reads_link(f: ast.FunctionDef) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr == "link" and isinstance(n.value, ast.Name) and n.value.id == "self"
        for n in ast.walk(f)
    )


def test_the_machine_stub_answers_every_fact_a_real_machine_reads_from_its_link() -> None:
    methods = _machine_methods()
    assert NOT_FACTS <= set(methods), (
        f"no such RtMachine method (renamed or removed): {sorted(NOT_FACTS - set(methods))}"
    )
    # A property or a parameterless method reading the link provides a fact the stub must also answer.
    facts = {
        name
        for name, f in methods.items()
        if _decorated(f, "property")
        or (len(f.args.args) == 1 and not f.args.kwonlyargs and _reads_link(f) and name not in NOT_FACTS)
    }
    missing = facts - _class_names(class_def("tests/machinestub.py", "MachineStub"))
    assert not missing, (
        f"tests/machinestub.py MachineStub does not answer (a double would fail reading them, after the merge): {sorted(missing)}"
    )


def _refuses(real: ast.arguments, mine: ast.arguments) -> list[str]:
    """What a call the product's method takes would fail on in this override."""
    have = [a.arg for a in [*mine.posonlyargs, *mine.args]]
    bad = [] if mine.vararg else [f"takes no `{a.arg}`" for a in real.args[len(have) :]]
    required = len(have) - len(mine.defaults)
    return bad + [f"requires `{name}`" for name in have[len(real.args) - len(real.defaults) : required]]


def _drifted(tree: ast.AST, real: dict[str, ast.FunctionDef]) -> list[str]:
    """`line Class.method why` for each override of a `MachineStub` subclass whose arguments are not the product method's."""
    doubles = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.ClassDef) and any(isinstance(b, ast.Name) and b.id == "MachineStub" for b in n.bases)
    ]
    return [
        f"{f.lineno} {cls.name}.{name} {why}"
        for cls in doubles
        for name, f in _methods(cls).items()
        if name in real and name != "__init__" and not _decorated(f, "property")
        for why in _refuses(real[name].args, f.args)
    ]


def test_a_machine_doubles_methods_take_the_product_methods_arguments() -> None:
    real = _machine_methods()
    bad = {
        p.name: b
        for p in sorted((ROOT / "tests").glob("*.py"))
        if (b := _drifted(ast.parse(p.read_text(encoding="utf-8")), real))
    }
    assert not bad, f"a double's method does not take what the product passes it: {bad}"


def test_a_drifted_signature_is_seen() -> None:
    real = _methods(ast.parse("class R:\n    def power(self, action, leg=None): ...\n").body[0])  # type: ignore[arg-type]  # a class by construction
    src = "class A(MachineStub):\n    def power(self, action): ...\nclass B(MachineStub):\n    def power(self, action, leg, extra): ...\nclass C(MachineStub):\n    def power(self, *a): ...\n"
    assert _drifted(ast.parse(src), real) == [
        "2 A.power takes no `leg`",
        "4 B.power requires `leg`",
        "4 B.power requires `extra`",
    ]


def test_no_machine_double_is_written_from_nothing() -> None:
    classes = (
        n
        for p in (ROOT / "tests").glob("*.py")
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
        if isinstance(n, ast.ClassDef)
    )
    bare = sorted(n.name for n in classes if re.fullmatch(r"_?(Fake)?Machine\w*", n.name) and not n.bases)
    assert not bare, (
        f"a machine double subclasses tests/machinestub.py MachineStub (the product's Status and arguments): {bare}"
    )


def test_a_removed_name_is_seen() -> None:
    surfaces, own = {"session_stub": {"close"}}, {"session_stub": set()}
    src = "session_stub(close=1, sent=[])\nsession_stub(do_release=1)\nother(do_release=1)\n"
    assert _unknown(ast.parse(src), surfaces, own) == ["2 session_stub.do_release"]
