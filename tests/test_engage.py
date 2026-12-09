"""
اختبارات المتابعة والتنبيهات.

المتابعة فعل **عام**: بتظهر لصاحب الحساب وأحيانًا لشبكته. وهي
كمان مش قابلة للتراجع بصمت — فك المتابعة إشارة أوضح من إنك
ماتابعتش أصلاً.

عشان كده معظم الاختبارات هنا على اللي **مابيتعملش**.
"""
import pytest

from src import engage


# ── الحد ────────────────────────────────────────────────────────────────

def test_threshold_matches_delivery():
    """
    لو الوظيفة ماتستاهلش توصلك على تليجرام، شركتها ماتستاهلش
    متابعة. حد واحد يمنع "الحماس" من إنه يبقى سلوك آلي.
    """
    assert engage.MIN_SCORE == 70


def test_daily_caps_are_modest():
    """
    عشرين متابعة في الساعة سلوك بوت مهما كان الحد. 4 ديسمبر: الناشرين
    بقوا 20 في اليوم بطلبك — بس متفرّقين دقيقة على الأقل بين كل واحد،
    فالعشرين بياخدوا أكتر من 20 دقيقة مش دقايق.
    """
    assert engage.DAILY_COMPANIES <= 10
    assert engage.DAILY_PEOPLE <= 20
    assert engage.POSTER_GAP[0] >= 60 and engage.DAILY_PEOPLE * engage.POSTER_GAP[0] >= 20 * 60


def test_send_is_opt_in():
    """
    الافتراضي معاينة. أي فعل عام لازم يتطلب نية صريحة — نفس
    قاعدة الدعوات.
    """
    import inspect
    src = inspect.getsource(engage.run)
    assert "if not send:" in src


# ── الزرار ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label", [
    "Following", "following", "متابَع", "Unfollow", "إلغاء المتابعة",
])
def test_already_following_is_detected(label):
    """
    أخطر حاجة هنا: الضغط على زرار مكتوب عليه "إلغاء المتابعة"
    بيفك متابعة قديمة. الكشف ده هو اللي بيمنع ده.
    """
    assert engage.ALREADY.search(label)


@pytest.mark.parametrize("label", ["Follow", "متابعة", "Follow Mozn"])
def test_not_following_is_actionable(label):
    assert not engage.ALREADY.search(label)


# ── الحالة ──────────────────────────────────────────────────────────────

def test_state_survives_a_corrupt_file(tmp_path, monkeypatch):
    """
    الملف كاش مش مصدر حقيقة. لو باظ، أسوأ حاجة إننا نفتح صفحة
    زيادة ونلاقي إننا متابعين — مش إننا نتابع مرتين.
    """
    bad = tmp_path / "engage.json"
    bad.write_text("{ليس JSON", encoding="utf-8")
    monkeypatch.setattr(engage, "STATE", bad)
    s = engage.load()
    assert s == {"companies": {}, "people": {}, "alerts": {}}


def test_daily_count_only_counts_today(monkeypatch, tmp_path):
    monkeypatch.setattr(engage, "STATE", tmp_path / "s.json")
    state = {"companies": {"a": "2020-01-01T00:00:00+00:00",
                           "b": engage._today() + "T10:00:00+00:00"}}
    assert engage.done_today(state, "companies") == 1


def test_company_slug_extracted():
    import re
    m = re.search(r"/company/([^/?]+)",
                  "https://www.linkedin.com/company/apt-watch/life/")
    assert m.group(1) == "apt-watch"


def test_one_company_once_per_run():
    """
    شركة عندها تلات وظايف عالية كانت بتاخد تلات خانات من الثمانية
    وتتابع تلات مرات. اتقاس: ElevenLabs و Cohere ظهروا 3 مرات كل
    واحد في أول معاينة.
    """
    jobs = [{"company_name": "Cohere", "title": "ML Engineer"},
            {"company_name": "cohere", "title": "AI Engineer"},
            {"company_name": "ElevenLabs", "title": "AI Engineer"}]
    plan = engage.plan_companies(jobs, {"companies": {}}, 8)
    assert [j["company_name"] for j in plan] == ["Cohere", "ElevenLabs"]


# ── تحديد الشركة ────────────────────────────────────────────────────────

def _hit(slug, name):
    return {"slug": slug, "name": name}


def pick(hits, want):
    """نفس منطق find_company بعد جلب النتايج."""
    w = engage.norm(want)
    exact = [h for h in hits if engage.norm(h["name"]) == w]
    if not exact:
        return ""
    clean = [h for h in exact if engage.norm(h["slug"]) == w]
    if clean:
        return clean[0]["slug"]
    return "" if len(exact) > 1 else exact[0]["slug"]


def test_clean_slug_wins_over_search_rank():
    """
    البحث عن "moss" رجّع `mossconstruct` أول نتيجة — شركة
    إنشاءات. الترتيب مش دليل هوية؛ المعرّف النضيف دليل أقوى.
    """
    hits = [_hit("mossconstruct", "Moss"), _hit("moss", "MOSS")]
    assert pick(hits, "moss") == "moss"


def test_ambiguous_is_skipped_not_guessed():
    """
    خمس شركات بنفس الاسم ومفيش معرّف نضيف: التخمين بيتابع شركة
    تانية باسمه. أرخص إننا نسيبها.
    """
    hits = [_hit("lean-tech-sp", "Lean-Tech"), _hit("lean-tech-sg", "Lean Tech"),
            _hit("leantechpro", "Leantech")]
    assert pick(hits, "Lean Tech") == ""


def test_single_match_passes():
    assert pick([_hit("happyrobot", "HappyRobot")], "HappyRobot") == "happyrobot"


def test_different_company_never_matches():
    """"Mozn Real Estate" شركة تانية خالص."""
    assert pick([_hit("moznrealestate", "Mozn Real Estate")], "Mozn") == ""


def test_state_records_the_slug_not_just_the_name():
    """
    بعد حادثة `mossconstruct` مكانش في طريقة نعرف بيها الصفحة
    اللي اتفتحت فعلاً — السجل كان بيحفظ اسم الشركة بس. سجل من
    غير المعرّف مابيسمحش بمراجعة.
    """
    import inspect
    src = inspect.getsource(engage.run)
    assert '"slug": slug' in src


def test_old_state_format_still_counts():
    """الملف القديم كان نص تاريخ، الجديد قاموس — الاتنين لازم يتقروا."""
    today = engage._today()
    state = {"companies": {
        "a": today + "T10:00:00+00:00",
        "b": {"at": today + "T11:00:00+00:00", "slug": "b-co"},
        "c": "2020-01-01T00:00:00+00:00",
    }}
    assert engage.done_today(state, "companies") == 2


def test_posters_plan_skips_followed_and_takes_newest(tmp_path):
    import json
    path = tmp_path / "posters.json"
    path.write_text(json.dumps({
        "a": {"url": "a", "name": "A", "last": "2026-12-01", "n": 1},
        "b": {"url": "b", "name": "B", "last": "2026-12-04", "n": 3},
        "c": {"url": "c", "name": "C", "last": "2026-12-03", "n": 1},
    }), encoding="utf-8")
    state = {"people": {"c": {"at": "2026-12-04"}}}
    assert [v["name"] for v in engage.posters_plan(state, 5, path)] == ["B", "A"]
    assert engage.posters_plan(state, 0, path) == []
    assert engage.DAILY_PEOPLE == 20


# ── الخانات اليومية مش للي مالوش صفحة (9 ديسمبر) ────────────────────────

def _job(name, **kw):
    return {"company_name": name, "title": kw.pop("title", "AI Engineer"),
            "ats": kw.pop("ats", "wellfound"), "description": kw.pop("description", ""), **kw}


def test_a_company_without_a_page_does_not_take_the_slot_again():
    """\n    9 ديسمبر: التمانية فشلوا بـ"مفيش مطابقة"، ونفس التمانية كل يوم لأن\n    الفشل ماكانش بيتسجّل — شركات جديدة ماكانتش بتاخد دورها.\n    """
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    state = {"companies": {}, "missed": {"brenin technologies": {"at": now, "why": engage.NO_MATCH}}}
    plan = engage.plan_companies([_job("Brenin Technologies"), _job("TensorPass")], state, 1)
    assert [j["company_name"] for j in plan] == ["TensorPass"]


def test_a_missed_company_is_tried_again_after_a_month():
    from datetime import datetime, timedelta, timezone
    old = (datetime.now(timezone.utc) - timedelta(days=engage.MISS_DAYS + 1)).isoformat()
    state = {"companies": {}, "missed": {"brenin technologies": {"at": old, "why": engage.NO_MATCH}}}
    assert engage.plan_companies([_job("Brenin Technologies")], state, 8)


def test_only_a_real_miss_is_remembered_not_a_network_error():
    assert engage.is_permanent_miss(engage.NO_MATCH)
    assert engage.is_permanent_miss(f"{engage.AMBIGUOUS} 3 شركة بنفس الاسم، مفيش وحدة واضحة")
    assert not engage.is_permanent_miss("Timeout 45000ms exceeded")
    assert not engage.is_permanent_miss("قراءة: Execution context was destroyed")


def test_old_state_without_missed_still_plans():
    assert engage.plan_companies([_job("TensorPass")], {"companies": {}}, 8)


@pytest.mark.parametrize("job", [
    _job("Alaa Boghdady likes this", ats="linkedin_post"),
    _job("Tamer Omar, MBA, PMP", ats="linkedin_post",
         description="Hiring.\nنشره على لينكدإن: Tamer Omar, MBA, PMP"),
    _job("AI Engineer", title="AI Engineer", ats="bayt"),
    _job("Client of MigrationIT", ats="naukrigulf"),
    _job("Confidential", ats="wuzzuf"),
    _job(""),
])
def test_names_that_are_not_companies_are_skipped(job):
    """الشركة ناقصة فاتحط اسم الناشر، أو سطر لايك، أو المسمى نفسه — مش شركة."""
    assert engage.skip_reason(job, {"companies": {}})


def test_a_post_that_names_its_company_still_counts():
    j = _job("BugXtract", ats="linkedin_post",
             description="Hiring.\nنشره على لينكدإن: Bassel Ahmed")
    assert engage.skip_reason(j, {"companies": {}}) == ""


@pytest.mark.parametrize("raw,clean", [
    ("Kendis - Scaling Agile Platform", "Kendis"),
    ("LearnTube.ai (backed by Google)", "LearnTube.ai"),
    ("Artha Labs (part of Attention Tag)", "Artha Labs"),
    ("Brenin Technologies", "Brenin Technologies"),
    ("Coca-Cola", "Coca-Cola"),
])
def test_search_uses_the_name_without_the_tagline(raw, clean):
    assert engage.search_name(raw) == clean


def test_match_on_the_cleaned_name():
    hits = [_hit("kendis-io", "Kendis"), _hit("kendis-shop", "Kendis Shop")]
    assert engage.match(hits, "Kendis - Scaling Agile Platform") == ("kendis-io", "")


def test_match_never_takes_a_near_name():
    """MiPrep AI رجّع iPrep.Ai بس (اتقاس 9 ديسمبر) — شركة تانية."""
    assert engage.match([_hit("iprepai", "iPrep.Ai")], "MiPrep AI") == ("", engage.NO_MATCH)
