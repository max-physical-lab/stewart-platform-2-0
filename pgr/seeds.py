"""The author's test of any ball on a push (tests/test_ballthrow.py) at every seed, not the three it names: which fail. seeds.py FIRST LAST"""
import sys
from tests.test_ballthrow import BALLS, LEVELS, test_a_push_gives_any_ball_the_speed_asked_in_time as case
from bench import RIG
n = bad = 0
for test in LEVELS:
    for ball in BALLS:
        for seed in range(int(sys.argv[1]), int(sys.argv[2]) + 1):
            n += 1
            try: case(RIG, test, ball, seed)
            except Exception as e:
                bad += 1; print("fails", test, ball, seed, type(e).__name__, str(e).splitlines()[0][:150], flush=True)
print(f"seeds {sys.argv[1]}-{sys.argv[2]}: {bad} of {n} cases fail")
