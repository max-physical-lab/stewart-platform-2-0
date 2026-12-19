"""The move verb accepts a speed share of the platform budget."""

from host.contract.verbtable import VERBS


def test_the_move_verb_has_a_speed_share_and_no_peak():
    move = next(v for v in VERBS if v.type == "move" and v.action is None)
    spec = {a.name: a for a in move.args}
    assert spec["speed"].type == "num" and spec["speed"].optional and "peak" not in spec
