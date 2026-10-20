"""tools/clouddash/server.py: a box job's checkout name maps to the session that queued its ref."""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("clouddash_server", os.path.join(HERE, "..", "tools", "clouddash", "server.py"))
assert spec and spec.loader
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


def test_job_names_map_to_the_sessions_that_queued_their_refs(tmp_path):
    out = tmp_path / "design" / "out"
    out.mkdir(parents=True)
    (out / "cloud-queue-a.tsv").write_text("# id owner ref\nq1\tcatch\t36e9e5d4aa\t8\t15\t-\tcmd\n")
    wt = tmp_path / ".claude" / "worktrees" / "x" / "design" / "out"
    wt.mkdir(parents=True)
    (wt / "cloud-queue-b.done.tsv").write_text("j1\tfork\td90247ad96\t8\t20\t-\tcmd\t/x\t0\t9\tdone\n"
                                               "j2\tdisturb\t36e9e5d4aa\t5\t5\t-\tcmd\n")
    got = server.labels(["36e9e5d-3235", "d90247a-1", "work-0d1af4c-58936", "abcdef0-9"], root=str(tmp_path))
    assert got == {"36e9e5d-3235": "catch+disturb", "d90247a-1": "fork",
                   "work-0d1af4c-58936": "gate / ad-hoc", "abcdef0-9": "ref abcdef0"}


def test_the_journal_names_owners_too_and_kpis_skips_torn_lines(tmp_path):
    out = tmp_path / "design" / "out"
    (out / "cloud").mkdir(parents=True)
    (out / "cloud-queue.journal").write_text("5\tadd\tj1\tcatch\t36e9e5d4aa\t8\t15\t-\tcmd\t/d\t1\t-\t-\n6\tstart\tj1\n")
    assert server.labels(["36e9e5d-1"], root=str(tmp_path)) == {"36e9e5d-1": "catch"}
    assert server.kpis(root=str(tmp_path)) == []
    (out / "cloud" / "kpi.jsonl").write_text('{"batch":"batch-1","useful_pct":50}\n{"torn\n{"batch":"batch-2"}\n')
    assert [r["batch"] for r in server.kpis(root=str(tmp_path))] == ["batch-1", "batch-2"]
