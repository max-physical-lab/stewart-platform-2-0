"""source/cloudplan.py: a branch's tests cut into parts and dealt into shares, and when the runs of a divided file are the whole file."""

import pytest

from source.cloudplan import CORES, PIECE, Part, cut, deal, digest, learn, parts, predict, ran, shares


def timed(
    tests: dict[str, float], start: float = 4.0, shared: dict[str, float] | None = None, needs: dict | None = None
) -> dict:
    shared, needs = shared or {}, needs or {}
    s = start + sum(tests.values()) + sum(shared.values())
    return {
        "s": s,
        "peak": 500,
        "start": start,
        "shared": shared,
        "tests": {t: [x, *needs.get(t, [])] for t, x in tests.items()},
    }


def named(dealt: list[Part]) -> list[str]:
    return [t for p in dealt for t in p.only or ()]


def test_a_long_file_is_cut_so_that_each_test_has_one_part_and_a_new_test_too():
    seen = timed({f"t{i}": 10.0 + i for i in range(30)})
    got = cut("tests/test_x.py", seen, PIECE)
    rest = [p for p in got if p.only is None]
    assert len(got) > 5 and len(rest) == 1, "one part is `everything but`: it runs what nobody has timed"
    assert sorted(named(got)) == sorted(rest[0].but), "what the rest leaves out is what the others run"
    assert len(set(named(got))) == len(named(got))
    assert max(p.s for p in got) < 1.3 * PIECE
    assert sum(p.s for p in got) == pytest.approx(seen["s"] + (len(got) - 1) * 4.0), "each part starts a process again"


@pytest.mark.parametrize(
    "seen",
    [
        {},
        timed({f"t{i}": 5.0 for i in range(10)}),
        {"s": 900.0, "peak": 500},  # its tests were never timed
        timed({"only": 900.0}),
        timed({f"t{i}": 8.0 for i in range(10)}, shared={"world": 60.0}),  # two parts would each build the world
    ],
    ids=["never seen", "short", "no tests known", "one test", "an expensive shared fixture"],
)
def test_a_file_that_gains_nothing_stays_whole(seen: dict):
    assert cut("tests/test_x.py", seen, PIECE) == [Part("tests/test_x.py", seen.get("s", 15.0), seen.get("peak", 1500))]


def test_tests_that_share_a_fixture_go_to_the_same_part():
    """Mutant: the shared fixtures left out of what a part costs (the tests of both worlds are mixed)."""
    tests = {f"{w}{i}": 9.0 for w in "ab" for i in range(6)}
    seen = timed(tests, shared={"a": 15.0, "b": 15.0}, needs={t: [t[0]] for t in tests})
    got = cut("tests/test_x.py", seen, 100.0)
    assert len(got) == 2
    assert {t[0] for t in next(p.only for p in got if p.only)} in ({"a"}, {"b"})


def test_a_part_survives_the_gates_json():
    for p in cut("tests/test_x.py", timed({f"t{i}": 40.0 for i in range(6)}), PIECE):
        assert Part.of(p.json()) == p


def test_the_shares_hold_every_part_once_and_get_smaller():
    seen = {f"tests/test_{i}.py": {"s": 5.0 + i % 50, "peak": 400} for i in range(600)}
    todo = parts(seen, seen, 8)
    dealt = shares(todo, 8)
    assert sorted(p.file for share in dealt for p in share) == sorted(seen)
    size = [sum(p.s for p in share) for share in dealt]
    assert size[0] > 2 * size[-1] and size[-1] > 100, "each share costs two pushes"
    ideal = sum(size) / (8 * CORES)
    assert ideal <= predict(dealt, 8) < 1.2 * ideal
    assert predict(dealt, 16) < predict(dealt, 8)


def test_a_small_branch_asks_for_few_shares():
    assert len(shares([Part(f"tests/test_{i}.py", 5.0) for i in range(20)], 8)) == 1


def test_equal_shares_keep_their_numbers_when_one_is_empty():
    assert deal([Part("a", 5.0)], [2.0, 2.0, 2.0]) == [[Part("a", 5.0)], [], []]


def test_a_page_test_file_is_never_divided():
    """node runs it whole. Mutant: cut like a pytest file (every part would run all of it)."""
    seen = timed({f"t{i}": 40.0 for i in range(6)})
    assert len(cut("tests/test_x.py", seen, PIECE)) > 1 and len(cut("tests/x.test.mjs", seen, PIECE)) == 1


def run(every: list[str], ran: list[str], rc: int = 0) -> dict:
    return {
        "rc": rc,
        "s": 10.0,
        "peak": 100,
        "part": True,
        "all": digest(every),
        "tests": {t: [1.0] for t in ran},
        "shared": {},
    }


def test_parts_are_the_file_only_together():
    every = ["a", "b", "c"]
    assert ran([run(every, ["a", "b"]), run(every, ["b", "c"])]) == ({"a", "b", "c"}, set()), "two plans that overlap"
    assert ran([run(every, ["a", "b"])]) is None, "a part is missing"
    assert ran([run(every, ["a", "b"]), run(["a", "b"], ["a", "b"])]) is None, "one machine did not see the third test"
    assert ran([run(every, every), {"rc": 137, "tests": {}}]) is None, (
        "a run that broke off says nothing about the file"
    )
    assert ran([]) is None and ran([run([], [])]) is None, "no test ran"


def test_a_test_that_one_run_skipped_and_another_passed_has_passed():
    every = ["a", "b", "c"]
    skips = run(every, ["a"]) | {"skipped": ["b", "c"]}
    assert ran([skips]) == ({"a"}, {"b", "c"})
    assert ran([skips, run(every, ["b"])]) == ({"a", "b"}, {"c"})


def test_the_seconds_of_a_divided_file_are_learned_from_its_parts():
    seen: dict = {}
    first = run(["a", "b"], ["a"]) | {"s": 45.0, "tests": {"a": [30.0, "w"]}, "shared": {"w": 10.0}}
    second = run(["a", "b"], ["b"]) | {"s": 47.0, "tests": {"b": [40.0]}}
    learn(seen, "f", [first, second])
    assert seen["f"] == {
        "s": 86.0,
        "peak": 100,
        "start": 6.0,
        "shared": {"w": 10.0},
        "tests": {"a": [30.0, "w"], "b": [40.0]},
    }
    learn(seen, "f", [second | {"tests": {"b": [20.0]}, "s": 26.0}])
    assert seen["f"]["tests"] == {"a": [30.0, "w"], "b": [20.0]}, "one part alone changes what it ran"
    learn(seen, "f", [first | {"rc": 1, "s": 99.0}])
    assert (seen["f"]["s"], seen["f"]["start"]) == (66.0, 6.0), "a red run does not tell how long the file takes"
    learn(seen, "g", [{"rc": 137, "s": 9.0, "peak": 100}])
    assert "g" not in seen


def test_a_long_file_that_was_red_is_still_divided_the_next_time():
    seen: dict = {}
    learn(seen, "f", [run(["a", "b", "c"], ["a", "b"]) | {"rc": 1, "s": 900.0, "tests": {"a": [80.0], "b": [90.0]}}])
    first, second = sorted(cut("f", seen["f"], PIECE), key=lambda p: p.only or ())
    assert first.but == second.only, "c, which was red, runs in the part that takes what nobody has timed"
