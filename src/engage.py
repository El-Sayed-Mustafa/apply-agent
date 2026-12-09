"""
متابعة الشركات والناشرين + تنبيهات البحث.

  python -m src.engage            → اعرض اللي هيتعمل (مفيش أي فعل)
  python -m src.engage --send     → نفّذ
  python -m src.engage --stats    → اللي اتعمل

الفكرة: لما وظيفة تعدّي حد التسليم، مش بس تتبعتلك — إحنا كمان
بنقرّبك من مصدرها. متابعة الشركة بتخلّي إعلاناتها الجاية تظهر
في الـfeed بتاعك، ومتابعة الناشر بتخلّي اسمك مألوف قبل ما تقدّم.

**الحد هو التقييم، مش الحماس.** مابنتابعش شركة وظيفتها جابت 40.
الفلترة هنا هي اللي بتفرق بين "اهتمام" و"سلوك آلي".

لينكدإن نفسه هو مرجع الحالة:

بنقرا الزرار الأول. لو مكتوب "Following" بنعدّي. الملف المحلي
كاش عشان نوفّر فتح صفحات — مش مصدر حقيقة. الفرق ده معناه إن
الملف لو اتمسح أو بقى قديم، أسوأ حاجة هتحصل إننا نفتح صفحة زيادة
ونلاقي إننا متابعين — مش إننا نتابع مرتين.

المتابعة فعل عام: بتظهر لصاحب الحساب، وأحيانًا لشبكته. عشان كده
`--send` مطلوبة صراحةً، وفي سقف يومي.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from . import runlog
from .linkedin import session
from .linkedin.session import BASE, Blocked
from .main import get_client

load_dotenv()

STATE = Path("state/engage.json")

# الحد اللي بيخلّي الوظيفة "حلوة": نفس حد التسليم على تليجرام.
# لو الوظيفة ماتستاهلش تشوفها، الشركة ماتستاهلش متابعة.
MIN_SCORE = int(os.getenv("ENGAGE_MIN_SCORE", "70"))

# سقوف يومية. المتابعة أخف من الدعوة بكتير، بس عشرين متابعة
# في الساعة سلوك بوت مهما كان الحد.
DAILY_COMPANIES = 8
# ناشرين وظايف AI (state/hiring_posters.json) — 20 في اليوم، طلب 4 ديسمبر 2026
DAILY_PEOPLE = int(os.getenv("ENGAGE_DAILY_PEOPLE", "20"))
POSTER_GAP = (60, 150)      # ثواني بين متابعة ناشر والتاني
DAILY_ALERTS = 3

FOLLOW_BTN = ('button[aria-label^="Follow"]',
              'button[aria-label^="متابعة"]')

# الزرار بيتغير نصه لما تكون متابع بالفعل
ALREADY = re.compile(r"^(following|متابَع|إلغاء المتابعة|unfollow)", re.I)


# ── الحالة المحلية ──────────────────────────────────────────────────────

def load() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"   ⚠ ملف الحالة مقروش: {exc}")
    return {"companies": {}, "people": {}, "alerts": {}}


def store(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                     encoding="utf-8")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _at(v) -> str:
    """الشكل القديم كان نص تاريخ؛ الجديد قاموس."""
    if isinstance(v, dict):
        return v.get("at") or ""
    return v or ""


def done_today(state: dict, kind: str) -> int:
    return sum(1 for v in state.get(kind, {}).values()
               if _at(v).startswith(_today()))


# ── اللي يستاهل ─────────────────────────────────────────────────────────

def targets(db) -> list[dict]:
    """
    الوظايف اللي عدّت الحد ووصلتك — دي بس اللي بنتحرّك ناحيتها.
    """
    scores = (db.table("scores").select("job_id,score_final")
              .gte("score_final", MIN_SCORE).execute().data)
    ids = [s["job_id"] for s in scores]
    if not ids:
        return []

    best = {}
    for s in scores:
        j = s["job_id"]
        if s["score_final"] > best.get(j, -1):
            best[j] = s["score_final"]

    out = []
    for i in range(0, len(ids), 100):
        rows = (db.table("jobs")
                .select("id,ats,company_name,title,url,description")
                .in_("id", ids[i:i + 100]).execute().data)
        for r in rows:
            r["score"] = best.get(r["id"], 0)
            out.append(r)

    out.sort(key=lambda r: -r["score"])
    return out


JS_COMPANY = r"""() => {
  const a = document.querySelector('main a[href*="/company/"]')
         || document.querySelector('a[href*="/company/"]');
  return a ? (a.getAttribute('href') || '') : '';
}"""


JS_SEARCH_CO = r"""() => {
  const out = [], seen = new Set();
  document.querySelectorAll('a[href*="/company/"]').forEach(a => {
    const m = ((a.getAttribute('href')||'').split('?')[0])
                .match(/\/company\/([^\/]+)/);
    if (!m) return;
    const slug = m[1];
    if (seen.has(slug)) return;
    const txt = (a.innerText||'').trim().split('\n')[0];
    if (!txt) return;
    seen.add(slug);
    out.push({slug: slug, name: txt.slice(0,60)});
  });
  return out.slice(0, 8);
}"""


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9؀-ۿ]", "", (name or "").lower())


def search_name(name: str) -> str:
    """
    اسم الشركة من غير الوصف اللي المواقع بتلزقه فيه: "Kendis - Scaling
    Agile Platform" و"LearnTube.ai (backed by Google)" (Wellfound، 9 ديسمبر).
    البحث بالاسم كله مابيلاقيش حاجة، والمطابقة بالظبط بتفشل.
    """
    s = re.sub(r"\s*[(\[].*?[)\]]", "", name or "")
    s = re.split(r"\s+[-–—|:]\s+", s)[0]
    return s.strip() or (name or "").strip()


# ── مين مايتدوّرش عليه ──────────────────────────────────────────────────
#
# 9 ديسمبر: التمانية كلهم فشلوا بـ"مفيش مطابقة"، وكل يوم نفس التمانية —
# الفشل ماكانش بيتسجّل، فأعلى الوظايف تقييمًا كانت بتاخد الخانات كل يوم
# والشركات الجديدة ماتجيش دورها. البحث نفسه كان شغال (TensorPass لقاها):
# Brenin Technologies وSMART VISIONS مالهمش صفحة على لينكدإن أصلاً.

NO_MATCH = "مفيش مطابقة بالاسم"
AMBIGUOUS = "⚠"
MISS_DAYS = 30          # الشركة الجديدة ممكن تعمل صفحة — نجرّب تاني بعد شهر

# سطر "فلان likes this" فوق المنشور مش اسم الناشر (harvest.SOCIAL)
_SOCIAL = re.compile(r"\b(?:likes?|loves?|celebrates?|supports?|finds|"
                     r"commented on|reposted|is curious about)\b.*\bthis$", re.I)
# "Confidential" (Wuzzuf) و"Client of MigrationIT" (Naukrigulf): مفيش شركة ندوّر عليها
_HIDDEN = re.compile(r"(?:confidential|undisclosed|client of|our client|a client|stealth)", re.I)
_POSTER = re.compile(r"نشره على لينكدإن: *(.+)")


def is_permanent_miss(note: str) -> bool:
    """مفيش صفحة أو في كذا وحدة بنفس الاسم — مش خطأ شبكة يتعاد بكرة."""
    return note.startswith(NO_MATCH) or note.startswith(AMBIGUOUS)


def skip_reason(j: dict, state: dict, now: datetime | None = None) -> str:
    """ليه الوظيفة دي مش هتاخد خانة شركة النهاردة. فاضي = تاخد."""
    name = (j.get("company_name") or "").strip()
    key = name.lower()
    if not key:
        return "من غير اسم شركة"
    if key in state.get("companies", {}):
        return "متابَعة"
    miss = state.get("missed", {}).get(key)
    if miss:
        now = now or datetime.now(timezone.utc)
        try:
            age = (now - datetime.fromisoformat(miss["at"])).days
        except Exception:
            age = 0
        if age < MISS_DAYS:
            return "مالهاش صفحة واضحة"
    if _SOCIAL.search(name):
        return "سطر تفاعل مش شركة"
    if _HIDDEN.match(name):
        return "الشركة مخفية"
    if key == (j.get("title") or "").strip().lower():
        return "الاسم هو المسمى الوظيفي"
    if j.get("ats") == "linkedin_post":
        # الشركة ناقصة في المنشور فاتحط اسم الناشر (harvest.to_job).
        # ده شخص — ومتابعة الناشرين ليها خطوتها (posters_plan).
        m = _POSTER.search(j.get("description") or "")
        if m and m.group(1).strip().lower() == key:
            return "اسم الناشر مش شركة"
    return ""


def plan_companies(jobs: list[dict], state: dict, room: int) -> list[dict]:
    """
    الشركة الواحدة مرة واحدة. من غير `picked`، شركة عندها تلات
    وظايف عالية بتاخد تلات خانات من الثمانية — وبتتابع تلات مرات.
    """
    plan, picked = [], set()
    for j in jobs:
        if len(plan) >= max(room, 0):
            break
        key = (j.get("company_name") or "").strip().lower()
        if key in picked or skip_reason(j, state):
            continue
        picked.add(key)
        plan.append(j)
    return plan


def find_company(page, name: str) -> tuple[str, str]:
    """
    دوّر على الشركة بالاسم. رجّع (المعرّف، ملاحظة).

    المطابقة على الاسم المطبَّع بالظبط، مش على أول نتيجة. البحث
    عن "Mozn" بيرجّع كمان `mozn-lab` و`Mozn Real Estate` — شركات
    تانية خالص. ونفس الدرس بتاع التحقق من اسم المدعوّ: الترتيب
    مش دليل هوية.
    """
    import urllib.parse
    try:
        page.goto(f"{BASE}/search/results/companies/?keywords="
                  + urllib.parse.quote(search_name(name)),
                  wait_until="domcontentloaded", timeout=45_000)
    except Exception as exc:
        return "", str(exc)[:50]

    session.human_pause(5, 9)
    session.guard(page)
    try:
        hits = page.evaluate(JS_SEARCH_CO)
    except Exception as exc:
        return "", f"قراءة: {exc}"[:50]

    return match(hits, name)


def match(hits: list[dict], name: str) -> tuple[str, str]:
    """اختار من نتايج البحث. فاضي + ملاحظة لو مفيش وحدة أكيدة."""
    want = norm(search_name(name))
    exact = [h for h in hits if norm(h["name"]) == want]
    if not exact:
        return "", NO_MATCH

    # الاسم المعروض مش كفاية. البحث عن "moss" رجّع 5 شركات كلها
    # اسمها المطبَّع "moss"، وأولاهم `mossconstruct` — شركة
    # إنشاءات. المعرّف نفسه دليل أقوى: الشركة الأصلية بياخد
    # الاسم نضيف، والباقي بيضيفوا لاحقة.
    want_slug = [h for h in exact if norm(h["slug"]) == want]
    if want_slug:
        return want_slug[0]["slug"], ""

    if len(exact) > 1:
        # مفيش معرّف نضيف ومطابقات كتير — التخمين هنا بيتابع
        # شركة تانية باسمه. أرخص إننا نسيبها.
        return "", f"{AMBIGUOUS} {len(exact)} شركة بنفس الاسم، مفيش وحدة واضحة"

    return exact[0]["slug"], ""


def company_slug(page, job_url: str) -> str:
    """افتح الإعلان وهات معرّف الشركة."""
    try:
        page.goto(job_url, wait_until="domcontentloaded", timeout=45_000)
    except Exception:
        return ""
    session.human_pause(4, 7)
    session.guard(page)
    try:
        href = page.evaluate(JS_COMPANY)
    except Exception:
        return ""
    m = re.search(r"/company/([^/?]+)", href or "")
    return m.group(1) if m else ""


# ── الأفعال ─────────────────────────────────────────────────────────────

def _follow_here(page) -> tuple[bool, str]:
    """
    اضغط متابعة على الصفحة المفتوحة.

    بنقرا الزرار الأول: لو مكتوب "Following" يبقى خلاص. الكشف
    ده هو اللي بيمنع إننا نضغط "إلغاء المتابعة" ونفك متابعة
    قديمة بالغلط.
    """
    for sel in FOLLOW_BTN:
        try:
            btn = page.query_selector(sel)
        except Exception:
            continue
        if not btn or not btn.is_visible():
            continue

        label = ((btn.get_attribute("aria-label") or "")
                 + " " + (btn.inner_text() or "")).strip()
        if ALREADY.search(label.strip()):
            return False, "متابع بالفعل"

        # زرار ظاهر بس برّه الشاشة (حصل مع Prenosis) بيوقّع
        # التشغيلة كلها بعد 30 ثانية. نعدّي الشركة دي بس.
        try:
            btn.click(timeout=10_000)
        except Exception:
            return False, "زرار المتابعة مش قابل للضغط"
        session.human_pause(2, 4)
        session.guard(page)
        return True, ""

    return False, "مفيش زرار متابعة"


def follow_company(page, slug: str) -> tuple[bool, str]:
    try:
        page.goto(f"{BASE}/company/{slug}/", wait_until="domcontentloaded",
                  timeout=45_000)
    except Exception as exc:
        return False, str(exc)[:60]
    session.human_pause(4, 8)
    session.guard(page)
    return _follow_here(page)


def follow_person(page, profile_url: str, name: str = "") -> tuple[bool, str]:
    """
    متابعة شخص من بروفايله. الزرار اسمه "Follow <الاسم>" (اتقاس 4
    ديسمبر)، وفي الصفحة زراير Follow تانية لناس مقترحين — فبنمسك زرار
    صاحب البروفايل بالاسم، مش أول زرار.
    """
    try:
        page.goto(profile_url, wait_until="domcontentloaded", timeout=45_000)
    except Exception as exc:
        return False, str(exc)[:60]
    session.human_pause(4, 8)
    session.guard(page)
    first = (name or "").split()[0] if (name or "").split() else ""
    if not first:
        return False, "من غير اسم — مش هنخمّن أنهي زرار"
    try:
        top = page.locator("main button[aria-label^='Following '], main button[aria-label^='Unfollow ']") \
            .filter(has_text=re.compile(".")).first
        if top.count() and first.lower() in (top.get_attribute("aria-label") or "").lower():
            return False, "متابع بالفعل"
        btn = page.locator(f"main button[aria-label^='Follow {first}']").first
        if not btn.count():
            # بعد المتابعة الزرار بيختفي من فوق ويروح جوّه More (اتقاس 4 ديسمبر)
            return False, "مفيش Follow ظاهر — متابَع بالفعل أو جوّه More"
        btn.click(timeout=10_000)
    except Exception as exc:
        return False, f"المتابعة: {type(exc).__name__}"
    session.human_pause(2, 4)
    session.guard(page)
    return True, ""


def posters_plan(state: dict, room: int, path: Path | None = None) -> list[dict]:
    """ناشرين وظايف AI لسه مش متابَعين — الأحدث والأكتر نشرًا الأول."""
    path = path or Path("state/hiring_posters.json")
    if room <= 0 or not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    done = state.get("people", {})
    todo = [v for k, v in data.items() if k not in done]
    todo.sort(key=lambda v: (v.get("last") or "", v.get("n", 0)), reverse=True)
    return todo[:room]


def set_alert(page, keyword: str, location: str) -> tuple[bool, str]:
    """
    التنبيه في لينكدإن = حفظ البحث. الزرار اسمه "Save".
    """
    import urllib.parse
    url = (f"{BASE}/jobs/search/?keywords={urllib.parse.quote(keyword)}"
           f"&location={urllib.parse.quote(location)}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    except Exception as exc:
        return False, str(exc)[:60]
    session.human_pause(5, 9)
    session.guard(page)

    for sel in ('button[aria-label*="alert" i]',
                'button[aria-label*="تنبيه"]',
                'button:has-text("Save")'):
        try:
            btn = page.query_selector(sel)
        except Exception:
            continue
        if not btn or not btn.is_visible():
            continue
        label = ((btn.get_attribute("aria-label") or "")
                 + " " + (btn.inner_text() or ""))
        if re.search(r"saved|محفوظ|إيقاف", label, re.I):
            return False, "التنبيه موجود"
        btn.click()
        session.human_pause(2, 4)
        session.guard(page)
        return True, ""

    return False, "مفيش زرار تنبيه"


# ── التشغيل ─────────────────────────────────────────────────────────────

def run(send: bool = False) -> dict:
    db = get_client()
    state = load()

    jobs = targets(db)

    room_c = DAILY_COMPANIES - done_today(state, "companies")
    room_p = DAILY_PEOPLE - done_today(state, "people")
    print(f"🎯 {len(jobs)} وظيفة فوق {MIN_SCORE}"
          f" · متاح النهاردة: {room_c} شركة، {room_p} شخص\n")

    plan = plan_companies(jobs, state, room_c)

    for j in plan:
        print(f"   {j['score']:>3}  {(j['company_name'] or '—')[:26]:<28}"
              f"{j['title'][:44]}")

    folks = posters_plan(state, room_p)
    if folks:
        print(f"\n👤 ناشرين وظايف AI ({len(folks)}):")
        for v in folks:
            print(f"   {v.get('name', '—')[:26]:<28}{v.get('title', '')[:40]}")

    if not send:
        print(f"\n(معاينة: {len(plan)} شركة، {len(folks)} ناشر. للتنفيذ: --send)")
        return {"planned": len(plan) + len(folks), "sent": 0}

    done = people_done = 0
    if not plan and not folks:
        print("مفيش حد جديد نتابعه النهاردة.")
        return {"planned": 0, "sent": 0}
    with session.browser(headless=False) as page:
        if not session.logged_in(page):
            return {"error": "مفيش جلسة LinkedIn"}
        try:
            for j in plan:
                # الوظايف من ATS رابطها على Greenhouse مش لينكدإن،
                # فمافيش لينك شركة نقراه — بندوّر بالاسم.
                url = j.get("url") or ""
                note = ""
                slug = (company_slug(page, url)
                        if "linkedin.com" in url else "")
                if not slug:
                    slug, note = find_company(page, j["company_name"] or "")
                if not slug:
                    print(f"   ✗ {(j['company_name'] or '—')[:24]:<26}"
                          f"{note or 'مالقيتش صفحة الشركة'}")
                    if is_permanent_miss(note):
                        # ماتاخدش خانة بكرة تاني (MISS_DAYS)
                        state.setdefault("missed", {})[
                            (j["company_name"] or "").strip().lower()] = {
                            "at": datetime.now(timezone.utc).isoformat(),
                            "why": note}
                        store(state)
                    continue
                ok, why = follow_company(page, slug)
                # المعرّف بيتسجّل مش الاسم بس. بعد حادثة
                # `mossconstruct` مكانش في طريقة نعرف بيها الصفحة
                # اللي اتفتحت فعلاً — سجل من غير المعرّف مابيسمحش
                # بمراجعة.
                key = (j["company_name"] or "").strip().lower()
                state["companies"][key] = {
                    "at": datetime.now(timezone.utc).isoformat(),
                    "slug": slug,
                    "url": f"{BASE}/company/{slug}/",
                    "followed": ok,
                    "job": j["title"][:80],
                }
                store(state)
                done += 1 if ok else 0
                print(f"   {'✅' if ok else '•'} {j['company_name'][:24]:<26}"
                      f"{slug[:24]:<26}{why} {note}".rstrip())
                session.human_pause(6, 12)

            for v in folks:
                url = v.get("url") or ""
                m = re.search(r"/company/([^/?#]+)", url)
                if m:
                    ok, why = follow_company(page, m.group(1))
                else:
                    ok, why = follow_person(page, url, v.get("name") or "")
                key = url.rstrip("/").lower()
                state["people"][key] = {"at": datetime.now(timezone.utc).isoformat(),
                                        "url": url, "name": v.get("name"),
                                        "followed": ok, "why": why}
                store(state)
                people_done += 1 if ok else 0
                print(f"   {'✅' if ok else '•'} {(v.get('name') or '—')[:26]:<28}{why}")
                # 20 في اليوم بس متفرّقين: دقيقة لدقيقتين ونص بين كل واحد.
                # 20 ورا بعض في دقايق = سلوك bot (test_daily_caps_are_modest)
                session.human_pause(*POSTER_GAP)
        except Blocked as b:
            store(state)
            return {"error": f"اعتراض: {b}", "sent": done + people_done}

    store(state)
    print(f"\n📊 اتابع {done} شركة · {people_done} ناشر")
    return {"planned": len(plan) + len(folks), "sent": done + people_done,
            "companies": done, "posters": people_done}


def show_stats() -> None:
    state = load()
    print(f"شركات متابَعة: {len(state.get('companies', {}))}\n")
    for name, v in sorted(state.get("companies", {}).items()):
        if isinstance(v, dict):
            print(f"   {name[:22]:<24}{v.get('slug', '—')[:26]:<28}"
                  f"{_at(v)[:10]}")
        else:
            print(f"   {name[:22]:<24}{'(قديم — مفيش معرّف)':<28}{_at(v)[:10]}")
    print()
    print(f"أشخاص متابَعين: {len(state.get('people', {}))}")
    print(f"تنبيهات: {len(state.get('alerts', {}))}")
    print(f"النهاردة: {done_today(state, 'companies')} شركة، "
          f"{done_today(state, 'people')} شخص")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="نفّذ فعلاً")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args()

    if a.stats:
        show_stats()
        return 0

    started = datetime.now(timezone.utc)
    r = run(send=a.send)
    if a.send:
        runlog.log("engage", started, r, r.get("planned"), r.get("sent"))
    if r.get("error"):
        print(f"❌ {r['error']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
