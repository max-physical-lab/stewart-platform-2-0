"""The scripts several test modules run: the live machine's cold-start story (STEPS) and the poses the plant's parts are checked at (POSES)."""

STEPS = [  # (command or None, seconds to run after it)
    (None, 0.05),
    ({"type": "power", "action": "enable"}, 0.3),
    ({"type": "mode", "mode": "move"}, 0.0),
    ({"type": "move", "target": [0] * 6, "speed": 1}, 1.2),
    ({"type": "mode", "mode": "balance"}, 0.6),
    ({"type": "sim", "action": "drop", "xy": [20, -10], "height": 20, "v": [30, 0]}, 1.0),
    ({"type": "power", "action": "stop"}, 0.2),
    ({"type": "power", "action": "release"}, 0.4),
]
POSES = [
    [0, 0, 0, 0, 0, 0],
    [0, 0, 25, 0, 0, 0],
    [0, 0, -25, 0, 0, 0],
    [15, -10, 10, 8, -6, 12],
    [0, 0, 0, 10, 0, 0],
    [0, 0, 0, 0, 0, 20],
    [20, 0, 0, 0, 0, 0],
]
