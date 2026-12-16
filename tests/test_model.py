import pytest
from build123d import Box, Location

from twin.model import register
from twin.step_parts import Part


def part(solid, body="", ns="acc", idx=(0,)):
    return Part(idx, ("x",), solid, (1, 1, 1), 0, body, ns)


MAIN = [part(Box(10, 10, 10).solid(), "ring", ns="")]


def test_register_drops_reference_and_specks():
    acc = [
        part(Box(10, 10, 10).solid(), "ring", idx=(0,)),
        part(Box(4, 4, 4).solid(), "NONE", idx=(1,)),
        part(Box(0.1, 0.1, 0.0001).solid(), "NONE", idx=(2,)),
    ]
    assert [p.id for p in register(acc, MAIN, "acc")] == ["acc-1#0"]


def test_register_rejects_shifted_frame():
    acc = [part((Location((0.5, 0, 0)) * Box(10, 10, 10)).solid(), "ring")]
    with pytest.raises(ValueError, match="off its main-CAD twin"):
        register(acc, MAIN, "acc")


def test_register_requires_a_reference():
    with pytest.raises(ValueError, match="no reference body"):
        register([part(Box(4, 4, 4).solid(), "NONE")], MAIN, "acc")
