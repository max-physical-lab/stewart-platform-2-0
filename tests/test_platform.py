"""source/platform.py: the float environment's key and fingerprint."""

import json
import re

from source import platform as float_env


def test_the_key_is_a_slug_of_os_arch_and_blas():
    f = float_env.fingerprint()
    assert re.fullmatch(r"[a-z0-9]+-[a-z0-9_]+-[a-z0-9]+", float_env.key())
    assert float_env.key() == f"{f['os']}-{f['arch']}-{f['blas']}"
    assert {"numpy", "numba", "llvmlite", "mujoco", "python"} <= set(f)


def test_the_threads_are_pinned_to_one_for_a_single_summation_order():
    import os

    assert {os.environ[v] for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")} == {"1"}


def test_a_provenance_record_carries_the_key_and_staleness_ignores_it(tmp_path):
    from source import provenance

    src = tmp_path / "in.txt"
    src.write_text("x")
    path = tmp_path / "provenance.json"
    e = provenance.record("p.json", "maker", "rerun", ["source/platform.py"], [src], path=path)
    assert e["platform"] == float_env.key()
    doc = provenance.read(path)
    doc["p.json"]["platform"] = "elsewhere"
    path.write_text(json.dumps(doc))
    assert provenance.stale("p.json", path=path) == []
