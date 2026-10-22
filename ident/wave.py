"""The square wave of the excitations (ident/servo.py, ident/suite.py), apart from servo.py so suite.py does not load scipy and numba."""

def square(t: float, period: float) -> float:
    return 1.0 if (t // (period / 2)) % 2 == 0 else -1.0
