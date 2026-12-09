"""
منشورات التوظيف على لينكدإن كمصدر وظايف.

  python -m src.harvest --dry-run   → دوّر واعرض من غير حفظ
  python -m src.harvest             → دوّر واحفظ الوظايف الجديدة

ليه الملف ده موجود:

كان في فجوة. مصادر الوظايف كلها APIs — Greenhouse و Lever و Ashby
والمجمّعات. والحاجة الوحيدة اللي بتقرا منشورات لينكدإن هي وحدة
الكومنتات، ووظيفتها تدوّر على منشور يستاهل تعليق — فبترمي أي منشور
توظيف لإنه مش هدف كومنت كويس.

يعني منشور فيه وظيفة كان بيتشاف وبيترمي. مفيش طريق أصلاً من
"منشور في لينكدإن" لـ"وظيفة في قاعدة البيانات".

وفي سبب تاني أهم: الـfeed بتاعك بيعكس شبكتك القديمة (Data Analyst).
فحتى لو الطريق كان موجود، اللي هيوصلك هو اللي الـfeed بيوريهولك.
عشان كده احنا **بندوّر** مش بنستنى الـfeed.

الحكم هنا للموديل مش لـregex: المنشور بيتقرا ويترد عليه "دي وظيفة
بالتفاصيل دي" أو "مش وظيفة". الـregex كان بيقرر بكلمات مفتاحية،
وده اللي خلى المنظومة تبان غبية.

الوظايف اللي بتطلع بتتحفظ في نفس جدول jobs، فبتمشي في نفس المسار
الموجود: الاستهداف → التقييم → تفصيل الـCV → تليجرام. مفيش مسار
تسليم جديد.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv
from google.genai import types

from . import genai_pool, runlog, targeting
from .adapters import Job
from .linkedin import session
from .linkedin.session import Blocked
from .main import get_client, reachable, save
from .scoring import (API_RETRIES, MODELS, _is_daily_quota,
                      _retry_delay)

load_dotenv()

CFG = "targeting.yaml"

# كام منشور نقرا في التشغيلة. القراءة نداء موديل لكل منشور، والحصة
# المجانية محدودة بالدقيقة — 25 بتخلص من غير 429.
#
# 17 نوفمبر: 25 كانت قليلة — منشور "REMOTE AI ENGINEER" (Hamed Minaei)
# فاتنا. دلوقتي بنقرا كتير، والفلتر الرخيص + ذاكرة اللي اتسأل قبل كده
# هما اللي بيحموا الحصة، مش العدد.
MAX_POSTS = int(os.getenv("HARVEST_MAX_POSTS", "150"))
# الصفحة الرئيسية: منشورات الناس اللي إنت متابعهم (ريكروترز ومهندسين)
FEED_SCROLLS = int(os.getenv("HARVEST_FEED_SCROLLS", "12"))
SEEN = "state/harvest_seen.json"
SEEN_DAYS = 21

# منشور التوظيف بيبقى طويل: مسمى وموقع ومتطلبات وطريقة تقديم.
# أي حاجة أقصر من كده مش هتطلّع وظيفة كاملة.
MIN_CHARS = 220

# ثانيتين بين النداءات: الحصة المجانية بتتقاس بالدقيقة
PACE = 2.0


# ── المنشورات ───────────────────────────────────────────────────────────

# مفيش data-urn في صفحة البحث (فيه في صفحات النشاط بس). الثابت
# الوحيد هو تسمية قارئ الشاشة اللي بتبدأ بيها كل بطاقة منشور.
#
# والنص بيتكرر: نفس المنشور بيتلفّ في تلات divs متداخلة بكلاسات
# مختلفة. بنمسك أول واحد لكل نص وبنرمي المتداخل.
JS_SEARCH = r"""() => {
  const isPost = t => /^(feed post|منشور)/i.test(t);
  const out = [], seen = new Set();
  // رقم المنشور (urn) مش في الكارت نفسه من أكتوبر 2026. لينكدإن بيحطه في
  // بيانات الصفحة جنب مفتاح الكارت: "TranslationState-null<key>" وبعده
  // "reactionState-urn:li:activity:<id>". الكروت اللي بتيجي بالتمرير
  // بياناتها في ردود الشبكة — بايثون بيكمّلها من هناك (urn_for).
  // بس سكريبتات البيانات — قراية الصفحة كلها كنص كانت بتوقّع الصفحة (Page crashed)
  const blob = [...document.querySelectorAll('script')]
    .map(s => s.textContent || '').filter(x => x.includes('TranslationState-null')).join(' ');
  document.querySelectorAll('div,li,article').forEach(e => {
    const t = (e.innerText || '').trim();
    if (t.length < 200 || t.length > 6000 || !isPost(t)) return;
    const k = t.slice(0, 150);
    if (seen.has(k)) return;
    seen.add(k);

    // أول لينك لناشر: شخص أو صفحة شركة ("Jobs In Middle East"، "MENA AI")
    const who = e.querySelector('a[href*="/in/"], a[href*="/company/"]');
    const links = [...e.querySelectorAll('a[href]')]
      .map(a => a.getAttribute('href') || '')
      .filter(h => /^(https?:|mailto:)/.test(h) && !/linkedin\.com\/(in|company)\//.test(h));

    const focus = e.matches('[componentkey^="update-card-focus"]') ? e
      : (e.querySelector('[componentkey^="update-card-focus"]') || e.closest('[componentkey^="update-card-focus"]'));
    const key = focus ? focus.getAttribute('componentkey')
      .replace(/^update-card-focus/, '').replace(/FeedType_.*$/, '') : '';
    let urn = '';
    if (key) {
      const i = blob.indexOf('TranslationState-null' + key);
      const m = i < 0 ? null : blob.slice(i, i + 800).match(/urn:li:(?:activity|ugcPost|share):\d{15,}/);
      urn = m ? m[0] : '';
    }
    // الشكل القديم، لو رجع
    const perma = e.querySelector('a[href*="/feed/update/urn:li:"], a[href*="/posts/"]');
    out.push({
      text: t.slice(0, 4000),
      who_url: who ? (who.getAttribute('href') || '').split('?')[0] : '',
      post_url: perma ? new URL(perma.getAttribute('href'), location.origin).href.split('?')[0] : '',
      key: key, urn: urn,
      links: [...new Set(links)].slice(0, 8)
    });
  });
  return out.slice(0, 30);
}"""

# ── لينك المنشور ولينك التقديم ─────────────────────────────────────────
URN = re.compile(r"urn:li:(?:activity|ugcPost|share):\d{15,}")


class Wire:
    """
    ردود لينكدإن اللي فيها بيانات الكروت اللي بتيجي بالتمرير. بنحفظ
    الرد نفسه، والنص بيتقري بعدين برّه الـcallback (Playwright المتزامن
    مابيحبش نقرا جوّاه).
    """

    def __init__(self):
        self.pending, self.text = [], ""

    def on_response(self, r):
        try:
            # بس رد الصفحة التالية من النتايج. قراية كل الردود (ميديا،
            # تتبّع…) كانت بتوقّع الصفحة — اتقاس 4 ديسمبر.
            if "/rsc-action/actions/pagination" in r.url:
                self.pending.append(r)
        except Exception:
            pass

    def drain(self) -> str:
        for r in self.pending:
            try:
                t = r.text()
            except Exception:
                continue
            if "TranslationState-null" in t:
                self.text += t
        self.pending = []
        return self.text


def urn_for(key: str, blob: str) -> str:
    """رقم المنشور من بيانات لينكدإن، بمفتاح الكارت."""
    if not key or not blob:
        return ""
    i = blob.find("TranslationState-null" + key)
    if i < 0:
        return ""
    m = URN.search(blob, i, i + 800)
    return m.group(0) if m else ""


def post_link(p: dict, blob: str = "") -> str:
    """لينك المنشور نفسه: القديم لو موجود، أو من رقمه."""
    if p.get("post_url"):
        return p["post_url"]
    urn = p.get("urn") or urn_for(p.get("key") or "", blob)
    return f"https://www.linkedin.com/feed/update/{urn}/" if urn else ""


# جوّه لينكدإن: هاشتاج وبحث وبروفايلات — مش صفحة تقديم. 110 من 300 وظيفة
# منشورات (15 نوفمبر – 4 ديسمبر) كانت بتفتح "#hiring" بدل المنشور.
_INTERNAL = re.compile(r"linkedin\.com/(?:search|feed/hashtag|in/|company/|school/|services/|"
                       r"groups/|events/|newsletters/|pulse/|posts/|feed/)", re.I)


def apply_links(links: list[str]) -> list[str]:
    """لينكات التقديم الحقيقية بس. safety/go بيتفك للينك اللي جوّاه."""
    out = []
    for h in links or []:
        if h.startswith("mailto:"):
            continue
        if "linkedin.com/safety/go" in h:
            q = urllib.parse.parse_qs(urllib.parse.urlparse(h).query).get("url")
            h = q[0] if q else ""
        if not h.startswith("http") or _INTERNAL.search(h):
            continue
        if h not in out:
            out.append(h)
    return out


# سطور الواجهة اللي بتتلم مع النص
NOISE = re.compile(
    r"^(feed post|منشور|follow|following|متابعة|·|•|like|comment|repost|send|"
    r"\d+[hdwmy]|\d+\s*(?:comments?|reposts?|likes?)|premium|"
    r"\s*•\s*(?:1st|2nd|3rd\+?)|see more|…\s*more|show more)\s*$", re.I)


# "فلان likes this" فوق منشور حد تاني اتفاعل معاه. ده مش الكاتب: 25 نوفمبر
# الشركة اتسجّلت "Alaa Boghdady likes this"، وأول لينك /in/ في الكارت
# بيبقى بتاع اللي عمل لايك مش اللي نشر.
SOCIAL = re.compile(r"\b(?:likes?|loves?|celebrates?|supports?|finds|"
                    r"commented on|reposted|is curious about)\b.*\bthis$", re.I)


def social(raw: str) -> bool:
    """المنشور ظاهر لأن حد من شبكتك اتفاعل معاه — لينك الناشر مش مضمون."""
    lines = [x.strip() for x in (raw or "").split("\n")]
    lines = [x for x in lines if x and not NOISE.match(x)]
    return bool(lines) and bool(SOCIAL.search(lines[0]))


def clean(raw: str) -> tuple[str, str]:
    """رجّع (اسم الكاتب، نص المنشور) بعد شيل سطور الواجهة."""
    lines = [x.strip() for x in (raw or "").split("\n")]
    lines = [x for x in lines if x and not NOISE.match(x)]
    if lines and SOCIAL.search(lines[0]):
        lines = lines[1:]
    author = lines[0] if lines else ""
    body = " ".join(lines[1:])
    return author[:80], re.sub(r"\s+", " ", body)[:4000]


# فلتر رخيص قبل نداء الموديل. الـregex هنا **مش** بيقرر إذا كان
# المنشور وظيفة — ده شغل الموديل. هو بس بيقرر المنشور يستاهل نداء
# ولا لأ، والحصة اليومية هي السبب: 14 منشور × نداء = ربع الحصة
# على منشورات معظمها مش وظايف أصلاً.
#
# مضبوط على الاسترجاع مش الدقة: أي شبهة توظيف بتعدّي للموديل.
HIRING = re.compile(
    r"hiring|we(?:'| a)re looking for|join (?:our|the) team|now recruiting|"
    r"vacanc|open (?:role|position)|apply (?:now|here|through|via)|"
    r"send your (?:cv|resume)|فرصة وظيفية|وظيفة شاغرة|وظائف|مطلوب|"
    r"نبحث عن|التقديم|أرسل السيرة", re.I)

# منشور حد بيدوّر لنفسه على شغل — عكس اللي احنا وراه بالظبط
SEEKING = re.compile(
    r"open to work|looking for (?:a |new )?(?:job|role|opportunit)|"
    r"seeking (?:a |new )?(?:job|role|opportunit)|أبحث عن (?:عمل|وظيفة|فرصة)|"
    r"متاح للعمل", re.I)


# مجالك. من غير ده، أي "hiring" بتاخد نداء: Polisher و Quantity Surveyor
# و SAP كانوا تلت منشورات التوظيف في الصفحة الرئيسية (17 نوفمبر).
# واسع عن قصد — القرار الحقيقي للموديل والاستهداف بعده.
ROLE = re.compile(
    r"\b(ai|a\.i\.|ml|llms?|genai|gen ai|generative|machine learning|artificial intelligence|"
    r"deep learning|nlp|computer vision|automations?|python|data scien\w*|"
    r"data (?:engineer|analy|platform)\w*|agents?|agentic|chatbots?|rag|backend|back-end|"
    r"full[- ]?stack|software (?:engineer|developer)|integration engineer|forward deployed|"
    r"solutions? (?:engineer|architect)|platform engineer|mlops|n8n|prompt engineer\w*)\b|"
    r"ذكاء اصطناعي|الذكاء الاصطناعي|تعلم الآلة|أتمتة|مهندس برمجيات|مطور|محلل بيانات|تحليل البيانات",
    re.I)


def worth_asking(text: str) -> bool:
    """يستاهل ندفع فيه نداء موديل؟ توظيف + في مجالك + مش حد بيدوّر لنفسه."""
    return bool(HIRING.search(text)) and bool(ROLE.search(text)) and not SEEKING.search(text)


def _seen() -> dict:
    import json
    try:
        return json.loads(open(SEEN, encoding="utf-8").read())
    except Exception:
        return {}


def _remember(seen: dict) -> None:
    """منشور اتسأل عنه مايتسألش تاني: نفس المنشورات بتطلع كل يوم."""
    import json
    from datetime import timedelta
    cut = (datetime.now(timezone.utc) - timedelta(days=SEEN_DAYS)).date().isoformat()
    keep = {k: v for k, v in seen.items() if v >= cut}
    os.makedirs(os.path.dirname(SEEN), exist_ok=True)
    with open(SEEN, "w", encoding="utf-8") as f:
        json.dump(keep, f)


def post_hash(text: str) -> str:
    import hashlib
    return hashlib.sha1(re.sub(r"\W+", "", text.lower())[:400].encode()).hexdigest()[:16]


def searches() -> list[str]:
    cfg = yaml.safe_load(open(CFG, encoding="utf-8")) or {}
    return (cfg.get("post_search") or {}).get("queries") or []


def scroll(page) -> None:
    """
    انزل لتحت. الماوس لازم يبقى فوق المحتوى: عند (0,0) بيبقى فوق شريط
    لينكدإن العلوي والعجلة مابتحرّكش حاجة — كده كنا بنقرا أول شاشة بس
    (اتقاس 17 نوفمبر: 8 منشورات ثابتة في 6 تمريرات، و30 بعد التصليح).
    """
    page.mouse.move(640, 600)
    page.mouse.wheel(0, 2400)
    session.human_pause(2, 3)
    page.keyboard.press("End")
    session.human_pause(3, 5)
    session.guard(page)


def collect_feed(page, scrolls: int = FEED_SCROLLS) -> list[dict]:
    """منشورات الصفحة الرئيسية — نفس قارئ البحث، نفس الشكل."""
    try:
        page.goto(f"{session.BASE}/feed/", wait_until="domcontentloaded", timeout=45_000)
    except Exception as exc:
        print(f"   ⚠ الصفحة الرئيسية: {exc}")
        return []
    session.human_pause(6, 9)
    session.guard(page)
    found: dict[str, dict] = {}
    wire = Wire()
    page.on("response", wire.on_response)
    try:
        for _ in range(scrolls):
            try:
                raw = page.evaluate(JS_SEARCH)
            except Exception as exc:
                print(f"   ⚠ تعذّرت قراءة الصفحة الرئيسية: {exc}")
                raw = []
            blob = wire.drain()
            for p in raw:
                author, body = clean(p["text"])
                if len(body) < MIN_CHARS or body[:160].lower() in found:
                    continue
                found[body[:160].lower()] = {"author": author,
                                             "author_url": "" if social(p["text"]) else p["who_url"],
                                             "post_url": post_link(p, blob),
                                             "links": p["links"], "text": body, "query": "feed"}
            scroll(page)
    finally:
        page.remove_listener("response", wire.on_response)
    return list(found.values())


def collect(page, queries: list[str], want: int = MAX_POSTS) -> list[dict]:
    """دوّر في منشورات لينكدإن وارجع اللي شكله إعلان وظيفة."""
    found: dict[str, dict] = {}

    # حصة لكل استعلام بدل ما الأول ياخد كله. من غير ده، أول
    # استعلامين بيملوا العدد المطلوب والاستعلامات الخليجية
    # والعربية — اللي هي أهم حاجة — مابتشتغلش أصلاً.
    per_query = max(2, want // max(len(queries), 1))
    wire = Wire()
    page.on("response", wire.on_response)
    try:
        return _collect(page, queries, want, per_query, found, wire)
    finally:
        page.remove_listener("response", wire.on_response)


def _collect(page, queries, want, per_query, found, wire) -> list[dict]:
    for q in queries:
        if len(found) >= want:
            break
        got = 0
        url = ("https://www.linkedin.com/search/results/content/?keywords="
               + urllib.parse.quote(q)
               + "&datePosted=%22past-week%22&sortBy=%22date_posted%22")
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        except Exception as exc:
            print(f"   ⚠ {q}: {exc}")
            continue

        session.human_pause(6, 10)
        session.guard(page)

        for _ in range(5):
            try:
                raw = page.evaluate(JS_SEARCH)
            except Exception as exc:
                # الابتلاع الصامت هنا هو اللي ضيّع علينا تشخيص كامل قبل كده
                print(f"   ⚠ تعذّرت قراءة نتايج «{q}»: {exc}")
                raw = []

            blob = wire.drain()
            for p in raw:
                if got >= per_query:
                    break
                author, body = clean(p["text"])
                if len(body) < MIN_CHARS:
                    continue
                key = body[:160].lower()
                if key in found:
                    continue
                got += 1
                found[key] = {
                    "author": author,
                    "author_url": "" if social(p["text"]) else p["who_url"],
                    "post_url": post_link(p, blob),
                    "links": p["links"],
                    "text": body,
                    "query": q,
                }

            if got >= per_query or len(found) >= want:
                break
            scroll(page)

    return list(found.values())[:want]


# ── الاستخراج ───────────────────────────────────────────────────────────

SCHEMA = {
    "type": "object",
    "properties": {
        "is_job": {
            "type": "boolean",
            "description": "منشور بيعلن عن وظيفة شاغرة محددة يقدر حد يقدّم عليها",
        },
        "title": {"type": "string", "description": "المسمى الوظيفي زي ما هو مكتوب"},
        "company": {"type": "string", "description": "اسم الشركة، أو '' لو مش مذكور"},
        "location": {"type": "string", "description": "المدينة والدولة، أو ''"},
        "remote_type": {"type": "string", "enum": ["remote", "hybrid", "onsite", "unknown"]},
        "apply": {
            "type": "string",
            "description": "رابط أو إيميل التقديم زي ما هو في المنشور، أو ''",
        },
        "summary": {
            "type": "string",
            "description": "المتطلبات والمهارات زي ما وردت. مترجمش ومتزوّدش من عندك.",
        },
    },
    "required": ["is_job", "title", "company", "location", "remote_type",
                 "apply", "summary"],
}

PROMPT = """اقرا منشور لينكدإن ده وقول هو إعلان وظيفة ولا لأ.

is_job = true بس لو المنشور بيعلن عن **وظيفة شاغرة محددة** ينفع حد
يقدّم عليها دلوقتي.

is_job = false لو المنشور:
- شخص بيدوّر على شغل لنفسه (Open to work)
- نصايح مهنية أو محتوى تقني أو رأي
- إعلان عن كورس أو ويبينار أو منتج
- تهنئة بوظيفة جديدة
- كلام عام عن سوق العمل أو "شركتنا بتكبر"
- **قايمة وظايف**: منشور بيسرد كذا وظيفة مع بعض ("10 AI roles
  hiring now"، "وظايف الأسبوع"). احنا عايزين وظيفة **واحدة
  محددة** بمسمى واحد — القايمة مالهاش مسمى ولا شركة ولا موقع

انقل الكلام زي ما هو من المنشور. متخترعش اسم شركة ولا موقع ولا
متطلبات مش مكتوبة — سيبها "" لو مش موجودة.

المنشور:
---
{text}
---"""


def extract(client, post: dict, models: list[str] | None = None) -> tuple[dict | None, str]:
    """رجّع (بيانات الوظيفة، الخطأ). None يعني مش وظيفة."""
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json", response_schema=SCHEMA)
    last = ""

    # نفس منطق التقييم: 429 على الدقيقة معناها استنى، و429 على اليوم
    # معناها الموديل ده مات — انط للي بعده. الفرق بينهم هو الفرق بين
    # تشغيلة بترجع 13 فشل وتشغيلة بترجع 13 وظيفة.
    for model in (models or MODELS):
        for attempt in range(API_RETRIES):
            try:
                r = client.models.generate_content(
                    model=model, contents=PROMPT.format(text=post["text"]),
                    config=cfg)
            except Exception as exc:
                msg = str(exc)
                last = f"{type(exc).__name__}: {msg[:90]}"
                if _is_daily_quota(msg):
                    break
                if not genai_pool.is_transient(msg):
                    break
                time.sleep((_retry_delay(msg) or 2 ** attempt) + 0.5)
                continue

            try:
                import json
                data = json.loads(r.text)
            except Exception as exc:
                last = f"رد مش JSON: {exc}"
                break

            if not data.get("is_job"):
                return None, ""
            if not (data.get("title") or "").strip():
                return None, ""
            return data, ""

    return None, last or "كل الموديلات فشلت"


# ── على دفعات ──────────────────────────────────────────────────────────
# الحصة المجانية بتتعدّ بالطلبات مش بالكلام: 125 منشور في اليوم كانوا
# 125 طلب وبياكلوا أغلب حصة Gemini قبل التقييم (اتقاس 21 نوفمبر). 8
# منشورات في الطلب = نفس الشغل بـ16 طلب.
BATCH_POSTS = int(os.getenv("HARVEST_BATCH", "8"))
POST_CHARS = 3500

RULES = PROMPT.rsplit("المنشور:\n", 1)[0]      # "لو المنشور:" موجودة فوق كمان

BATCH_SCHEMA = {
    "type": "object",
    "properties": {"posts": {"type": "array", "items": {
        "type": "object",
        "properties": {"n": {"type": "integer", "description": "رقم المنشور زي ما هو مكتوب [n]"},
                       **SCHEMA["properties"]},
        "required": ["n", *SCHEMA["required"]],
    }}},
    "required": ["posts"],
}


def batch_prompt(posts: list[dict]) -> str:
    body = "\n\n".join(f"[{i}]\n---\n{p['text'][:POST_CHARS]}\n---"
                       for i, p in enumerate(posts, 1))
    return (f"{RULES}\nتحت {len(posts)} منشور، كل واحد برقمه [n]. رجّع في posts عنصر "
            "واحد لكل منشور بنفس رقمه — كل منشور لوحده، متدمجش اتنين ومتنقلش "
            f"معلومة من منشور لمنشور.\n\n{body}")


def extract_batch(client, posts: list[dict],
                  models: list[str] | None = None) -> tuple[list[dict | None] | None, str]:
    """
    (بيانات كل منشور بالترتيب — None للي مش وظيفة، الخطأ). لو الطلب كله
    فشل بترجع (None، السبب) والمنشورات دي بتتسأل تاني التشغيلة الجاية.
    """
    import json
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json", response_schema=BATCH_SCHEMA)
    last = ""
    for model in (models or MODELS):
        for attempt in range(API_RETRIES):
            try:
                r = client.models.generate_content(
                    model=model, contents=batch_prompt(posts), config=cfg)
            except Exception as exc:
                msg = str(exc)
                last = f"{type(exc).__name__}: {msg[:90]}"
                if _is_daily_quota(msg) or not genai_pool.is_transient(msg):
                    break
                time.sleep((_retry_delay(msg) or 2 ** attempt) + 0.5)
                continue
            try:
                items = json.loads(r.text).get("posts") or []
            except Exception as exc:
                last = f"رد مش JSON: {exc}"
                break
            out: list[dict | None] = [None] * len(posts)
            for it in items:
                n = it.get("n")
                if isinstance(n, int) and 1 <= n <= len(posts) and it.get("is_job") \
                        and (it.get("title") or "").strip():
                    out[n - 1] = it
            return out, ""
    return None, last or "كل الموديلات فشلت"


# ── ناشرين وظايف الـAI ─────────────────────────────────────────────────
# اللي نشر وظيفة عدّت الاستهداف بيتسجّل هنا، و`src.engage` بيتابعه —
# عشان منشوراته الجاية (غالبًا وظايف تانية من نفس النوع) تظهر في الفيد
# بتاعك وتتقري من `collect_feed`. طلب 4 ديسمبر 2026.
POSTERS = Path("state/hiring_posters.json")


def remember_poster(post: dict, job, path: Path | None = None) -> None:
    url = (post.get("author_url") or "").split("?")[0]
    if not re.search(r"linkedin\.com/(?:in|company)/[^/]+", url):
        return
    path = path or POSTERS
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        data = {}
    key = url.rstrip("/").lower()
    now = datetime.now(timezone.utc).isoformat()
    v = data.get(key) or {"url": url if url.endswith("/") else url + "/", "n": 0, "first": now}
    v.update(name=(post.get("author") or "")[:80], last=now, n=v.get("n", 0) + 1,
             title=(job.title or "")[:100], location=(job.location or "")[:60])
    data[key] = v
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


class _Row:
    """أقل شكل تحتاجه targeting.evaluate."""

    def __init__(self, j):
        self.title = j.title
        self.location = j.location
        self.remote_type = j.remote_type
        self.description = j.description


def subject_line(text: str) -> str:
    """
    "Email Subject: Remote AI Engineer – Your Full Name" → بالاسم بتاعك.
    كتير من منشورات التقديم بالإيميل بتشترط عنوان معيّن، والإيميل اللي
    من غيره بيضيع.
    """
    m = re.search(r"subject(?:\s*line)?\s*[:：\-–]\s*([^\n]{3,120})", text or "", re.I)
    if not m:
        return ""
    s = m.group(1).strip()
    # نص المنشور سطر واحد، فالعنوان بيلزق فيه اللي بعده — بنقطع بعد
    # "Your Full Name" (اللي بيبقى آخره دايمًا) أو عند نهاية الجملة
    ph = re.search(r"[\[(]?\b(?:your|candidate)\s*(?:full\s*)?name\b[\])]?", s, re.I)
    s = s[:ph.start()] + "Elsayed Mustafa" if ph else re.split(r"(?<=[\w)])\.\s|\s{2,}", s)[0]
    return s.strip(" .")


def to_job(post: dict, data: dict) -> Job:
    """
    حوّل الاستخراج لوظيفة.

    الشركة لما تكون ناقصة بناخد اسم الناشر: البصمة محتاجة حاجة ثابتة،
    و"مجهولة" لكل المنشورات هتخلي وظايف مختلفة تبان مكررة.
    """
    company = (data.get("company") or "").strip() or (post["author"] or "لينكدإن")
    apply = (data.get("apply") or "").strip()
    email = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", apply)
    # الترتيب: لينك تقديم حقيقي → المنشور نفسه → mailto → بروفايل اللي نشر
    real = apply_links(post["links"])
    if apply.startswith("http") and not apply_links([apply]):
        apply = ""                       # الموديل نقل لينك هاشتاج أو بحث
    apply_url = apply if apply.startswith("http") else (real[0] if real else "")
    apply_url = (apply_url or post.get("post_url")
                 or (f"mailto:{email.group(0)}" if email else "") or post["author_url"] or "")

    body = data.get("summary") or post["text"]
    if apply and not apply.startswith("http"):
        # إيميل التقديم لازم يوصله — مش هيلاقيه في الرابط
        body = f"{body}\n\nطريقة التقديم: {apply}"
        subject = subject_line(post["text"])
        if subject:
            body += f"\nعنوان الإيميل: {subject}"
    # مين نشر: التحية في الخطاب بتتبني عليه (cover.greeting)
    if post.get("author"):
        body += f"\nنشره على لينكدإن: {post['author']}"

    return Job(
        company_name=company[:120],
        ats="linkedin_post",
        external_id=post["text"][:120],
        title=(data.get("title") or "").strip()[:160],
        location=(data.get("location") or "").strip()[:120] or None,
        remote_type=data.get("remote_type") or "unknown",
        description=body[:6000],
        url=apply_url or None,
        posted_at=datetime.now(timezone.utc).isoformat(),
    )


def dedupe(jobs: list[Job]) -> list[Job]:
    """
    شيل المكرر جوّا التشغيلة.

    البصمة فيها اسم الشركة، ولما اتنين يعيدوا نشر نفس الإعلان
    الموديل بيقرا اسم الناشر كشركة — فنفس الوظيفة بتاخد بصمتين
    وبتوصلك مرتين. بنقارن على المسمى والموقع بس.
    """
    seen, out = set(), []
    for j in jobs:
        # أول جزء من الموقع بس: "Toronto, Ontario" و"Toronto,
        # Ontario, Canada" نفس المكان — والفرق ده لوحده كان بيمرّر
        # الإعلان مرتين.
        # الموقع لما يكون ناقص في نسخة وموجود في التانية، المفتاح
        # بيختلف والإعلان بيعدّي مرتين — حصل مع Qualcomm AI Hub.
        # المسمى لوحده كفاية لما مفيش موقع نقارن بيه.
        city = (j.location or "").split(",")[0]
        k = (re.sub(r"\W+", "", (j.title or "").lower()),
             re.sub(r"\W+", "", city.lower()) or None)
        title_only = (k[0], None)
        if k in seen or title_only in seen or (k[1] and (k[0], None) in seen):
            continue
        seen.add(k)
        if k[1] is None:
            seen.add(title_only)
        out.append(j)
    return out


# ── التشغيل ─────────────────────────────────────────────────────────────

def run(dry: bool = False, limit: int = MAX_POSTS) -> dict:
    from google import genai

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return {"error": "مفيش GEMINI_API_KEY"}

    queries = searches()
    if not queries:
        return {"error": f"مفيش post_search.queries في {CFG}"}

    print(f"🔎 {len(queries)} بحث\n")
    down = reachable()
    if down:
        return {"error": f"{down} — ما فتحناش لينكدإن"}

    with session.browser(headless=False) as page:
        if not session.logged_in(page):
            return {"error": "مفيش جلسة LinkedIn"}
        try:
            posts = collect(page, queries, want=limit)
            feed = collect_feed(page)
        except Blocked as b:
            return {"error": f"اعتراض: {b}"}

    have = {p["text"][:160].lower() for p in posts}
    posts += [p for p in feed if p["text"][:160].lower() not in have]
    print(f"📰 {len(posts)} منشور ({len(feed)} من الصفحة الرئيسية)\n")
    client = genai_pool.client()
    jobs, skipped = [], 0

    asked = repeat = calls = 0
    seen = _seen()
    today = datetime.now(timezone.utc).date().isoformat()
    todo = []
    for p in posts:
        if not worth_asking(p["text"]):
            skipped += 1
            continue
        h = post_hash(p["text"])
        if h in seen or h in {post_hash(t["text"]) for t in todo}:
            repeat += 1                 # اتسأل عنه في تشغيلة قبل كده
            continue
        todo.append(p)

    for i in range(0, len(todo), BATCH_POSTS):
        chunk = todo[i:i + BATCH_POSTS]
        if calls:
            time.sleep(PACE)
        calls += 1
        results, err = extract_batch(client, chunk)
        if results is None:
            # مش بنفتكرهم — يتسألوا تاني التشغيلة الجاية
            skipped += len(chunk)
            print(f"   ⚠ {len(chunk)} منشور: {err[:70]}")
            continue
        asked += len(chunk)
        for p, data in zip(chunk, results):
            seen[post_hash(p["text"])] = today
            if not data:
                skipped += 1
                continue
            j = to_job(p, data)
            # الدور والأهلية الاتنين. الوظيفة من منشور إحنا اللي
            # بنركّبها، فمالهاش قيمة كتالوج تخلّينا نحتفظ باللي
            # مايعديش — والضجيج بيوصل لجغرافيا زي Chennai و Tokyo.
            verdict = targeting.evaluate(_Row(j))
            if not verdict.eligible:
                skipped += 1
                print(f"   ↷ {j.title[:42]:<44}{verdict.reason[:28]}")
                continue
            jobs.append(j)
            if not dry:
                remember_poster(p, j)
            print(f"   ✅ {j.title[:42]:<44}{(j.company_name or '')[:22]:<24}"
                  f"{j.location or '—'}")

    jobs = dedupe(jobs)
    if not dry:
        _remember(seen)

    saved = []
    if jobs and not dry:
        saved = save(get_client(), jobs)

    print(f"\n📊 {len(posts)} منشور · {asked} اتسألوا في {calls} طلب · {repeat} اتسألوا قبل كده · "
          f"{len(jobs)} وظيفة · {skipped} مستبعد · {len(saved)} جديدة")
    if dry:
        print("(--dry-run: مفيش حفظ)")
    return {"posts": len(posts), "feed": len(feed), "asked": asked, "calls": calls,
            "repeat": repeat,
            "jobs": len(jobs), "saved": len(saved)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="من غير حفظ")
    ap.add_argument("--limit", type=int, default=MAX_POSTS)
    a = ap.parse_args()

    started = datetime.now(timezone.utc)
    r = run(dry=a.dry_run, limit=a.limit)
    if not a.dry_run:
        runlog.log("harvest", started, r, r.get("posts"), r.get("saved"))
    if r.get("error"):
        print(f"❌ {r['error']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
