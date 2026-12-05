"""core/durable.py: replace_file leaves the old file or the new one, never half, and no temporary file; fullsync flushes the directory.
test_one_atomic_replace_implementation: core/durable.py is the only production module that renames over a file (every atomic write goes
through it)."""

import ast
import errno
import os
from pathlib import Path

import pytest

from core import durable

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # the scan reads every production module: any Python change can add a rename over a file
RENAME_ATTRS = {"rename", "renames"}  # Path.rename, os.rename, os.renames: any receiver
OS_MOVES = {"replace", "rename", "renames"}  # the os functions that rename over a file
SHUTIL_MOVES = {"move"}


def _production_files():
    """Every production .py of the checkout: no tests, no hidden (.claude, .git) or virtual-env directories."""
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if any(part.startswith(".") or part in ("tests", "node_modules") for part in rel.parts):
            continue
        yield rel


def _bindings(tree: ast.AST):
    """What the module binds: `import os as o` -> o is os; `from os import replace as r` -> r is os.replace; `from os import *` -> the
    names os/shutil move with, bare. Returns (module aliases, from-imported names, star-imported modules)."""
    modules, names, stars = {"os": "os", "shutil": "shutil"}, {}, set()  # (the bare names count even unimported: getattr(os, ...))
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name in ("os", "shutil"):
                    modules[a.asname or a.name] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module in ("os", "shutil"):
            for a in n.names:
                if a.name == "*":
                    stars.add(n.module)
                else:
                    names[a.asname or a.name] = (n.module, a.name)
    return modules, names, stars


def _is_move(module: str, attr: str) -> bool:
    return (module == "os" and attr in OS_MOVES) or (module == "shutil" and attr in SHUTIL_MOVES)


def _rename_calls(tree: ast.AST):
    """A rename over a file, however it is spelled: .rename/.renames on any receiver; os or shutil moves through a module alias, a
    from-import (alias included), or a star import; getattr(os|shutil, "replace"|...); Path.replace(target=...) by keyword; and a
    one-argument .replace(x) (Path.replace takes its target as the one positional; str.replace takes two). dataclasses.replace is
    excluded by its receiver. Production has no one-argument .replace call, so the rule costs nothing there."""
    modules, names, stars = _bindings(tree)
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Attribute):
            recv = f.value.id if isinstance(f.value, ast.Name) else None
            if f.attr in RENAME_ATTRS:
                yield n
            elif recv in modules and _is_move(modules[recv], f.attr):
                yield n
            elif f.attr == "replace" and recv != "dataclasses" and (any(k.arg == "target" for k in n.keywords) or (len(n.args) == 1 and not n.keywords)):
                yield n
        elif isinstance(f, ast.Name):
            if f.id in names and _is_move(*names[f.id]):
                yield n
            elif any(f.id in OS_MOVES if m == "os" else f.id in SHUTIL_MOVES for m in stars):
                yield n
            elif f.id == "getattr" and len(n.args) == 2 and isinstance(n.args[0], ast.Name) and n.args[0].id in modules:
                name = n.args[1]
                if isinstance(name, ast.Constant) and isinstance(name.value, str) and _is_move(modules[n.args[0].id], name.value):
                    yield n


def test_one_atomic_replace_implementation():
    hits = []
    for rel in _production_files():
        if rel.as_posix() == "core/durable.py":
            continue
        tree = ast.parse((ROOT / rel).read_text(), str(rel))
        hits += [f"{rel.as_posix()}:{n.lineno}" for n in _rename_calls(tree)]
    assert hits == [], "rename over a file outside core/durable.py (use durable.replace_file / write_file / AtomicWriter): " + ", ".join(hits)


@pytest.mark.parametrize(
    "src",
    [
        "import os as o\no.replace(a, b)",
        "from os import replace as r\nr(a, b)",
        "from os import *\nreplace(a, b)",
        "import shutil as sh\nsh.move(a, b)",
        "from shutil import move\nmove(a, b)",
        "getattr(os, 'replace')(a, b)",
        "p.replace(target=q)",
        "p.replace(q)",
        "p.rename(q)",
    ],
)
def test_the_guard_catches_every_spelling_of_a_rename(src):
    assert len(list(_rename_calls(ast.parse(src)))) == 1, src


@pytest.mark.parametrize("src", ["s.replace('a', 'b')", "dataclasses.replace(obj, x=1)", "os.path.join(a, b)"])
def test_the_guard_leaves_string_and_dataclass_replace_alone(src):
    assert list(_rename_calls(ast.parse(src))) == [], src


def test_round_trip_replaces_the_whole_file(tmp_path):
    p = tmp_path / "state.json"
    p.write_bytes(b"old, longer than the new")
    durable.replace_file(p, b"new")
    assert p.read_bytes() == b"new"
    assert os.listdir(tmp_path) == ["state.json"]


def test_a_failed_replace_keeps_the_old_file_and_removes_the_temporary(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    p.write_bytes(b"old")

    def boom(*_):
        raise OSError("power cut")

    monkeypatch.setattr(durable.os, "replace", boom)
    with pytest.raises(OSError):
        durable.replace_file(p, b"new")
    monkeypatch.undo()
    assert p.read_bytes() == b"old" and os.listdir(tmp_path) == ["state.json"]


def test_fullsync_flushes_the_directory_after_the_rename(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    flushed = []
    monkeypatch.setattr(durable, "fsync_dir", lambda d: flushed.append(d))
    durable.replace_file(p, b"x")
    assert flushed == [tmp_path]
    durable.replace_file(p, b"y", fullsync=False)
    assert flushed == [tmp_path]


def test_exclusive_never_replaces_an_existing_target(tmp_path):
    p = tmp_path / "rec.json"
    p.write_bytes(b"first")
    with pytest.raises(FileExistsError):
        durable.replace_file(p, b"second", exclusive=True)
    assert p.read_bytes() == b"first" and os.listdir(tmp_path) == ["rec.json"]
    durable.replace_file(tmp_path / "new.json", b"x", exclusive=True)
    assert (tmp_path / "new.json").read_bytes() == b"x" and sorted(os.listdir(tmp_path)) == ["new.json", "rec.json"]


def test_an_existing_target_keeps_its_mode_and_a_new_file_is_0644(tmp_path):
    p = tmp_path / "m.json"
    p.write_bytes(b"a")
    os.chmod(p, 0o600)
    durable.replace_file(p, b"b")
    assert p.stat().st_mode & 0o777 == 0o600
    q = tmp_path / "n.json"
    durable.replace_file(q, b"c")
    assert q.stat().st_mode & 0o777 == 0o644


def test_abort_leaves_no_temporary_and_no_target(tmp_path):
    p = tmp_path / "x.bin"
    w = durable.AtomicWriter(p)
    w.f.write(b"partial")
    w.abort()
    assert os.listdir(tmp_path) == []


def test_a_refused_full_sync_falls_back_to_fsync(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(durable.fcntl, "fcntl", lambda fd, cmd: (_ for _ in ()).throw(OSError(errno.ENOTTY, "exFAT")))
    monkeypatch.setattr(durable.os, "fsync", lambda fd: calls.append(fd))
    durable.fsync_dir(tmp_path)
    assert len(calls) == 1


def test_any_other_full_sync_failure_raises_and_is_not_papered_over(tmp_path, monkeypatch):
    # The F_FULLFSYNC branch, on every platform: Linux has no such constant, so the test supplies one (the value is never sent to a real fcntl).
    monkeypatch.setattr(durable.fcntl, "F_FULLFSYNC", 51, raising=False)
    calls = []
    monkeypatch.setattr(durable.fcntl, "fcntl", lambda fd, cmd: (_ for _ in ()).throw(OSError(errno.EIO, "disk gone")))
    monkeypatch.setattr(durable.os, "fsync", lambda fd: calls.append(fd))
    with pytest.raises(OSError):
        durable.fsync_dir(tmp_path)
    assert calls == []


def test_a_failed_fsync_raises_where_fullfsync_does_not_exist(tmp_path, monkeypatch):
    """The plain-fsync branch (Linux, or a filesystem that refuses F_FULLFSYNC with ENOTSUP): an fsync failure surfaces, it is not swallowed."""
    monkeypatch.delattr(durable.fcntl, "F_FULLFSYNC", raising=False)
    monkeypatch.setattr(durable.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(errno.EIO, "disk gone")))
    with pytest.raises(OSError, match="disk gone"):
        durable.fsync_dir(tmp_path)


def test_a_failed_start_leaves_neither_the_descriptor_nor_the_temporary(tmp_path, monkeypatch):
    def no_chmod(*_):
        raise OSError("chmod refused")

    monkeypatch.setattr(durable.os, "chmod", no_chmod)
    with pytest.raises(OSError, match="chmod refused"):
        durable.AtomicWriter(tmp_path / "x.bin")
    assert os.listdir(tmp_path) == []


def test_move_all_moves_in_order_and_a_failure_puts_back_what_moved_and_removes_the_folder(tmp_path, monkeypatch):
    for n in ("a", "b", "c"):
        (tmp_path / n).write_text(n)
    files = [tmp_path / n for n in ("a", "b", "c")]
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(Path(src).name)
        if len(calls) == 3:
            raise OSError("another volume")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError, match="another volume"):
        durable.move_all(files, tmp_path / "dest")
    monkeypatch.undo()
    assert calls == ["a", "b", "c", "a", "b"] and not (tmp_path / "dest").exists() and [f.read_text() for f in files] == ["a", "b", "c"]
    durable.move_all(files, tmp_path / "t" / "dest")
    assert sorted(p.name for p in (tmp_path / "t" / "dest").iterdir()) == ["a", "b", "c"] and not any(f.exists() for f in files)
    with pytest.raises(FileExistsError):
        durable.move_all([], tmp_path / "t" / "dest")  # a folder that is there is never moved into


def test_free_name_is_the_base_or_the_first_numbered_one_not_there(tmp_path):
    base = tmp_path / "x"
    assert durable.free_name(base) == base
    base.mkdir()
    (tmp_path / "x-2").mkdir()
    assert durable.free_name(base) == tmp_path / "x-3"
