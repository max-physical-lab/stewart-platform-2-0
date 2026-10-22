"""Return's suffix on space/shard.py: k shards cover the job list once, in order within each."""

import argparse

import pytest

from space import shard


def test_shards_partition_the_jobs():
    jobs = list(range(23))
    parts = [shard.take(jobs, shard.parse(f"{i}/4")) for i in range(4)]
    assert sorted(sum(parts, [])) == jobs and all(p == sorted(p) for p in parts)
    assert shard.take(jobs, None) == jobs and shard.suffix(None) == "" and shard.suffix((1, 4)) == "_s1of4"


@pytest.mark.parametrize("bad", ["4/4", "-1/3", "x", "1/0"])
def test_bad_shards_are_refused(bad):
    with pytest.raises(argparse.ArgumentTypeError):
        shard.parse(bad)
