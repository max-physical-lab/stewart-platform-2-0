"""#632: the bench drills of the G474 firmware exist only in the test builds. `MPO!` (the motor supply's switch opened behind the core's back, the mains cut of 12-12)
is compiled only with HAL_PROF, the unbounded protocol-error callback (the A arm of the #632 test) only with HAL_ERRCB_UNGATED, and only the envs named below define
either: a production image that could be told to cut its own supply, or that logs every CAN protocol error, is the failure this guards against. Each check is run
on a mutated copy that breaks it (the guard goes red)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

G474 = Path(__file__).resolve().parent.parent / "firmware" / "g474"
DRILLS = (("src/usb_link.c", "MPO_WORD", "HAL_PROF"), ("src/hal_can_irq.c", "(void)said;", "HAL_ERRCB_UNGATED"))
TEST_ENVS = {
    "HAL_PROF": {"drg_st10_prof", "drg_st10_prof_ungated", "drg_st10_trace", "drg_st10_trace_ctl"},
    "HAL_ERRCB_UNGATED": {"drg_st10_prof_ungated"},
}


def guarded(text: str, needle: str, macro: str) -> bool:
    """Every line holding `needle` sits inside an `#ifdef macro` (an `#else` of it does not count)."""
    stack: list[tuple[str, bool]] = []  # (macro, inside the #ifdef branch)
    seen = False
    for line in text.splitlines():
        s = line.strip()
        if m := re.match(r"#\s*ifdef\s+(\w+)", s):
            stack.append((m.group(1), True))
        elif re.match(r"#\s*(?:if|ifndef)\b", s):
            stack.append(("", True))
        elif re.match(r"#\s*else\b", s) and stack:
            stack[-1] = (stack[-1][0], False)
        elif re.match(r"#\s*endif\b", s) and stack:
            stack.pop()
        elif needle in line:
            seen = True
            if (macro, True) not in stack:
                return False
    return seen


def env_flags(ini: str) -> dict[str, str]:
    """env -> its section's text (the `extends` and `build_flags` lines are what the checks read)."""
    return {m.group(1): m.group(2) for m in re.finditer(r"^\[env:(\w+)\]\n(.*?)(?=^\[|\Z)", ini, re.S | re.M)}


def ini_text(g474: Path) -> str:
    return "\n".join(p.read_text() for p in [g474 / "platformio.ini", *sorted(g474.glob("machines/*/envs.ini"))])


def findings(g474: Path) -> list[str]:
    bad = [f"{f}: `{n}` is not inside #ifdef {m}" for f, n, m in DRILLS if not guarded((g474 / f).read_text(), n, m)]
    envs = env_flags(ini_text(g474))
    for name, body in envs.items():
        for macro, allowed in TEST_ENVS.items():
            if re.search(rf"-D{macro}\b", body) and name not in allowed:
                bad.append(f"env {name} defines {macro}: only {sorted(allowed)} may")
    for macro, allowed in TEST_ENVS.items():
        if macro == "HAL_ERRCB_UNGATED" and not (
            allowed <= set(envs) and "extends = env:drg_st10_prof" in envs["drg_st10_prof_ungated"]
        ):
            bad.append(
                "env drg_st10_prof_ungated is missing or does not extend drg_st10_prof (B arm = A arm but the callback)"
            )
    return bad


def test_the_drills_are_in_the_test_builds_only() -> None:
    assert findings(G474) == []


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    import shutil

    shutil.copytree(G474, tmp_path / "g474", ignore=shutil.ignore_patterns(".pio", "build*"))
    return tmp_path / "g474"


def mutate(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{path.name}: the mutation's site moved: {old!r}"
    path.write_text(text.replace(old, new, 1))


def test_the_copy_is_clean(copy: Path) -> None:
    assert findings(copy) == []


def test_a_drill_word_outside_hal_prof_is_caught(copy: Path) -> None:
    mutate(
        copy / "src/usb_link.c",
        'static const char HNG_WORD[] = "HNG!\\n";\nstatic const char MPO_WORD[] = "MPO!\\n";',
        'static const char HNG_WORD[] = "HNG!\\n";\n#endif\nstatic const char MPO_WORD[] = "MPO!\\n";\n#ifdef HAL_PROF',
    )
    assert any("MPO_WORD" in f for f in findings(copy))


def test_the_ungated_callback_outside_its_macro_is_caught(copy: Path) -> None:
    mutate(copy / "src/hal_can_irq.c", "#ifdef HAL_ERRCB_UNGATED", "#if 1")
    assert any("HAL_ERRCB_UNGATED" in f for f in findings(copy))


def test_a_production_env_that_defines_a_drill_macro_is_caught(copy: Path) -> None:
    mutate(
        copy / "machines/stewart/envs.ini",
        "[env:drg_st10]\nextends",
        "[env:drg_st10]\nbuild_flags = -DHAL_ERRCB_UNGATED=1\nextends",
    )
    assert any("env drg_st10 defines HAL_ERRCB_UNGATED" in f for f in findings(copy))
