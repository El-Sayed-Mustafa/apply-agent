"""
اختبارات تنضيف jobs.

الخطر هنا مش إنه مايمسحش — الخطر إنه يمسح تاريخك: الـFK على التقييمات
والتقديمات CASCADE. الحماية في SQL نفسها، فبنتأكد إنها مكتوبة.
"""
import re
from pathlib import Path

from src import prune

SQL = (Path(__file__).resolve().parents[1] / "sql" / "009_prune_jobs.sql").read_text(encoding="utf-8")


class FakeRpc:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def rpc(self, name, params):
        self.calls.append((name, params))
        data = self.answers.pop(0)

        class R:
            def execute(self_inner):
                return type("Res", (), {"data": data})()
        return R()


def test_loops_until_a_short_batch():
    db = FakeRpc([{"deleted": 10, "stripped": 3}, {"deleted": 4, "stripped": 0}])
    total = prune.prune(db, batch=10)
    assert total == {"deleted": 14, "stripped": 3}
    assert len(db.calls) == 2
    assert db.calls[0][0] == "prune_jobs"


def test_one_call_when_nothing_to_do():
    db = FakeRpc([{"deleted": 0, "stripped": 0}])
    assert prune.prune(db, batch=10) == {"deleted": 0, "stripped": 0}
    assert len(db.calls) == 1


def test_stops_after_max_batches():
    db = FakeRpc([{"deleted": 5, "stripped": 5}] * (prune.MAX_BATCHES + 5))
    prune.prune(db, batch=5)
    assert len(db.calls) == prune.MAX_BATCHES


def test_every_table_that_points_at_jobs_is_kept():
    """أي جدول FK على jobs لازم يبقى في _keep، وإلا هيتمسح بالـCASCADE."""
    for table in ("scores", "score_attempts", "deliveries", "applications",
                  "approval_requests", "application_documents"):
        assert re.search(rf"from {table}\b", SQL), table
    assert SQL.count("not exists (select 1 from _keep") == 2


def test_strip_window_is_past_scoring_window():
    """شيل الوصف قبل ما التقييم يخلص = وظايف بتتقيّم من غير وصف."""
    from src import scoring
    assert prune.STRIP_DAYS > scoring.MAX_DAYS


def test_function_is_not_open_to_anon():
    assert "revoke all on function prune_jobs" in SQL
