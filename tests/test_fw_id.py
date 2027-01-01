"""The firmware identity (firmware/g474/fwid.py): comments and whitespace do not move FW_ID, code and literals do."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "fwid", Path(__file__).resolve().parents[1] / "firmware" / "g474" / "fwid.py"
)
assert _SPEC and _SPEC.loader
fwid = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fwid)
fw_id, normalise = fwid.fw_id, fwid.normalise

FLAGS = ["-DFW_LOCK_ERR=50e-6", "-DSTM32G474xx"]
CODE = 'static const char *name = "a//b";\nint add(int a, int b) {\n    return a + b; /* sum */\n}\n'


def tree(root: Path, core: str, src: str = "int main(void) { return 0; }\n") -> Path:
    for sub, text in (("core", core), ("src", src), ("include", "#define N 6\n")):
        (root / sub).mkdir(parents=True, exist_ok=True)
        (root / sub / f"f.{'h' if sub == 'include' else 'c'}").write_text(text)
    return root


def test_comments_are_removed_and_literals_kept():
    assert normalise('s = "x // y"; // gone\nt = 1; /* a\n b */ u;') == 's = "x // y"; t = 1; u;'
    assert normalise('s = "/* not a comment */"; /* gone */ t;') == 's = "/* not a comment */"; t;'
    assert normalise("char q = '\"'; // note\nint x;") == "char q = '\"'; int x;"
    assert normalise('s = "a   b";') == 's = "a   b";'


def test_a_directive_keeps_its_line_and_code_after_it_starts_a_new_one():
    assert (
        normalise("#define X 1 // n\n  int a;\n\t\tint b;\n#if X\nint c;")
        == "#define X 1\nint a; int b;\n#if X\nint c;"
    )


def test_line_splice_joins_and_a_continued_line_comment_still_comments():
    assert normalise("#define A 1 \\\n    + 2\n") == "#define A 1 + 2"
    assert normalise("int a; // x \\\nint b;\n") == "int a;"


def test_comment_only_edit_keeps_the_id(tmp_path):
    a = tree(tmp_path / "a", CODE)
    b = tree(
        tmp_path / "b",
        CODE.replace("return", "/* result */ return // now\n   ").replace("int add", "// adder\nint add"),
    )
    assert fw_id(a, FLAGS) == fw_id(b, FLAGS)


def test_whitespace_only_edit_keeps_the_id(tmp_path):
    a = tree(tmp_path / "a", CODE)
    b = tree(tmp_path / "b", "\n\n" + CODE.replace("    ", "\t\t").replace("a + b", "a   +   b") + "\n\n")
    assert fw_id(a, FLAGS) == fw_id(b, FLAGS)


def test_code_edit_changes_the_id(tmp_path):
    base = fw_id(tree(tmp_path / "a", CODE), FLAGS)
    assert fw_id(tree(tmp_path / "b", CODE.replace("a + b", "a - b")), FLAGS) != base


def test_a_change_inside_a_literal_changes_the_id(tmp_path):
    base = fw_id(tree(tmp_path / "a", CODE), FLAGS)
    assert fw_id(tree(tmp_path / "b", CODE.replace('"a//b"', '"a/b"')), FLAGS) != base
    assert fw_id(tree(tmp_path / "c", CODE.replace('"a//b"', '"a  //b"')), FLAGS) != base


def test_the_build_flags_change_the_id(tmp_path):
    a = tree(tmp_path / "a", CODE)
    assert fw_id(a, FLAGS) != fw_id(a, FLAGS + ["-DFW_FLAG_EVERY=5"])


def test_the_build_s_machine_header_is_part_of_the_id(tmp_path):
    a = tree(tmp_path / "a", CODE)
    (a / "machine.h").write_text("#define FW_N 6\n")
    before = fw_id(a, FLAGS, extra=("machine.h",))
    (a / "machine.h").write_text("#define FW_N 2\n")
    assert fw_id(a, FLAGS, extra=("machine.h",)) != before
