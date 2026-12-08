

def test_retired_aggregators_stay_out_of_the_cycle():
    """
    themuse و remotive طلّعوا صفر وظيفة مؤهلة من 60. التقاعد
    قرار تشغيلي — الدوال سايبة لو رجعنا نحتاجهم.
    """
    from src import aggregators
    for name in aggregators.RETIRED:
        assert name not in aggregators.AGGREGATORS
        assert hasattr(aggregators, f"fetch_{name}")


# ── We Work Remotely (RSS) ──────────────────────────────────────────────

WWR_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
  <title>Acme AI: Senior Machine Learning Engineer</title>
  <region>Anywhere in the World</region>
  <category>Back-End Programming</category>
  <description>&lt;p&gt;Build &lt;b&gt;LLM&lt;/b&gt; agents.&lt;/p&gt;</description>
  <pubDate>Tue, 08 Dec 2026 22:00:18 +0000</pubDate>
  <guid>https://weworkremotely.com/remote-jobs/acme-ai-senior-machine-learning-engineer</guid>
  <link>https://weworkremotely.com/remote-jobs/acme-ai-senior-machine-learning-engineer?utm_source=rss</link>
</item>
<item><title>No company prefix here</title><guid>x</guid></item>
</channel></rss>"""


def test_wwr_title_is_split_into_company_and_job():
    """الفيد مالوش حقل للشركة: العنوان نفسه "الشركة: الوظيفة"."""
    from src import aggregators
    jobs = aggregators.parse_wwr(WWR_RSS)
    assert len(jobs) == 1
    j = jobs[0]
    assert j.company_name == "Acme AI"
    assert j.title == "Senior Machine Learning Engineer"
    assert j.ats == "weworkremotely"
    assert j.external_id == "acme-ai-senior-machine-learning-engineer"
    assert j.url.endswith("acme-ai-senior-machine-learning-engineer")   # من غير utm
    assert j.location == "Anywhere in the World" and j.remote_type == "remote"
    assert j.description == "Build LLM agents."
    assert j.posted_at.startswith("2026-12-08T22:00:18")


def test_wwr_feeds_do_not_duplicate(monkeypatch):
    """الفيد العام وفيد البرمجة بيتقاطعوا — نفس الوظيفة تتحسب مرة."""
    from src import aggregators

    class R:
        content = WWR_RSS
        def raise_for_status(self): pass

    monkeypatch.setattr(aggregators.requests, "get", lambda *a, **k: R())
    assert len(aggregators.fetch_weworkremotely()) == 1


def test_workingnomads_id_comes_from_the_link(monkeypatch):
    from src import aggregators
    monkeypatch.setattr(aggregators, "_get", lambda url: [{
        "url": "https://www.workingnomads.com/job/go/2082294/",
        "title": "AI Engineer", "description": "<p>Python</p>",
        "company_name": "Peroptyx", "location": "", "pub_date": "2026-12-08T13:28:45-05:00",
    }])
    [j] = aggregators.fetch_workingnomads()
    assert (j.ats, j.external_id, j.company_name) == ("workingnomads", "2082294", "Peroptyx")
    assert j.location == "Anywhere" and j.description == "Python"


def test_new_remote_boards_are_in_the_cycle():
    from src import aggregators
    assert {"weworkremotely", "workingnomads"} <= set(aggregators.AGGREGATORS)
