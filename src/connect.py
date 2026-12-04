"""
دعوات LinkedIn.

  python -m src.connect --login      → سجّل دخولك مرة واحدة
  python -m src.connect              → معاينة: مين هيتبعتله (من غير إرسال)
  python -m src.connect --send       → ابعت فعلاً، جوّه الميزانية
  python -m src.connect --stats      → الاستهلاك والحالة

بيشتغل على جهازك مش على GitHub — محتاج جلسة LinkedIn بتاعتك، وحطّ
جلسة زي دي على سيرفر معناه إن اللي يوصل للسيرفر يوصل لحسابك.

ثلاث ضمانات، كل واحدة في طبقة مختلفة:

  الداتابيز   قيد unique على الرابط — مستحيل يتبعت لنفس الشخص مرتين
  الكود       ميزانية أسبوعية ويومية بتتحسب من التاريخ الفعلي
  المتصفح     أي علامة اعتراض من LinkedIn → وقف فوري وقفل الجلسة

والافتراضي معاينة مش إرسال. الدعوة فعل ما بيترجعش، فالتشغيل الأول
لازم تشوفه بعينك.
"""
from __future__ import annotations

import argparse
import os
import random
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from .linkedin import invites, people, session
from .linkedin.session import Blocked
from .main import get_client

load_dotenv()

# سقف LinkedIn الأسبوعي للحسابات المجانية حوالي 100. بنشتغل تحته
# بهامش واضح — الاقتراب من السقف نفسه بيرفع احتمال المراجعة.
# 4 ديسمبر 2026: اتقاس القبول — 154 من 305 دعوة اتقبلت (~50%)، فاتزوّدت
# من 60/12 لـ80/14 — 80 هو الهامش اللي الاختبار بيحرسه تحت سقف لينكدإن (~100).
WEEKLY_BUDGET = int(os.getenv("CONNECT_WEEKLY", "80"))
DAILY_BUDGET = int(os.getenv("CONNECT_DAILY", "14"))
PER_RUN = int(os.getenv("CONNECT_PER_RUN", "6"))
PAUSE_EVERY = 4          # وقفة أطول كل كام دعوة
WITHDRAW_PER_RUN = int(os.getenv("CONNECT_WITHDRAW_PER_RUN", "20"))


def _since(db, **kw) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()
    return len(db.table("contacts").select("id")
               .not_.is_("invited_at", "null")
               .gte("invited_at", cutoff).execute().data)


def budget_left(db) -> tuple[int, int, int]:
    """(المتاح دلوقتي، الأسبوعي المتبقي، اليومي المتبقي)"""
    week = WEEKLY_BUDGET - _since(db, days=7)
    day = DAILY_BUDGET - _since(db, days=1)
    return max(0, min(week, day, PER_RUN)), max(0, week), max(0, day)


def known_keys(db) -> set[str]:
    return {r["profile_key"] for r in
            db.table("contacts").select("profile_key").execute().data}


def target_companies(db, limit: int = 6) -> list[dict]:
    """
    الشركات اللي ليها سلاج LinkedIn، الأولوية للـ tier الأقل.

    السلاج بيتحل مرة واحدة ويتخزن. من غيره الشركة بتتخطى — البحث عن
    اسم شركة بيستهلك من سقف البحث، وده أغلى من إننا نستنى.
    """
    rows = db.table("companies").select("name,linkedin_slug,tier") \
        .eq("status", "active").not_.is_("linkedin_slug", "null") \
        .order("tier").limit(limit).execute().data
    return rows


def url_of(company: dict, keywords: str) -> str:
    """الصفحة اللي الشخص اتلقى فيها — بنرجعلها وقت الإرسال."""
    from urllib.parse import quote
    u = f"https://www.linkedin.com/company/{company['linkedin_slug']}/people/"
    return u + (f"?keywords={quote(keywords)}" if keywords else "")


def _warn_gone(company: dict) -> None:
    """رسالة على تليجرام: صفحة شركة مستهدفة اتشالت. الفشل هنا مش قاتل."""
    try:
        from . import telegram
        telegram.send(f"⚠️ صفحة <b>{telegram.esc(company['name'])}</b> على لينكدإن مش موجودة "
                      f"(<code>{telegram.esc(company['linkedin_slug'])}</code>). "
                      "طلبات التواصل مع ناسها واقفة لحد ما الـslug يتحدّث — قولّي وأنا أظبطه.")
    except Exception:
        pass


def gather(page, db, companies: list[dict], need: int) -> list[dict]:
    """اسحب مرشحين جداد من صفحات الشركات، مفلترين ومرتبين بالأولوية."""
    seen = known_keys(db)
    out: list[dict] = []

    # ناس التوظيف الأول: العرض الافتراضي للتاب بيطلّع مهندسين، وهما
    # مش بيظهروا غير لما تدوّر عليهم بالاسم. وهما أولوية أولى — دول
    # اللي بيقروا تقديمك فعلاً.
    passes = [("recruiter", 12), ("talent", 10), ("", 25)]

    for c in companies:
        if len(out) >= need * 3:      # نجمع أكتر من اللازم عشان نختار الأحسن
            break
        for kw, want in passes:
            try:
                found = people.company_people(
                    page, c["linkedin_slug"], want=want, keywords=kw)
            except Blocked:
                raise
            except people.CompanyGone:
                # مش هنحاول الكلمات التانية على صفحة مش موجودة — وبلّغ مرة
                print(f"   ⚠️ صفحة {c['name']} على لينكدإن اتشالت "
                      f"(linkedin.com/company/{c['linkedin_slug']}) — الـslug محتاج يتحدّث")
                _warn_gone(c)
                break
            except Exception as exc:
                print(f"   (تخطّينا {c['name']}/{kw or 'all'} — {type(exc).__name__})")
                continue

            for p in found:
                if p["profile_key"] in seen:
                    continue
                kind = people.classify(p["headline"])
                if not kind:
                    continue
                seen.add(p["profile_key"])
                out.append(p | {"company": c["name"], "kind": kind,
                                "page": url_of(c, kw),
                                "source": f"company:{c['linkedin_slug']}"})

            session.human_pause(4, 9)

    out.sort(key=lambda p: people.PRIORITY.get(p["kind"], 9))
    return out


def record(db, p: dict, status: str, note: str = "") -> None:
    row = {"profile_key": p["profile_key"], "profile_url": p["profile_url"],
           "name": p.get("name"), "headline": p.get("headline"),
           "company": p.get("company"), "source": p.get("source"),
           "status": status, "note": note[:300] or None}
    if status == "pending":
        row["invited_at"] = datetime.now(timezone.utc).isoformat()
    try:
        db.table("contacts").upsert(row, on_conflict="profile_key").execute()
    except Exception as exc:
        print(f"   (تسجيل {p.get('name')} فشل — {type(exc).__name__}: {exc})"[:130])


# ── القبول والسحب ───────────────────────────────────────────────────────

def _set_status(db, key: str, status: str, note: str = "") -> None:
    row = {"status": status, "responded_at": datetime.now(timezone.utc).isoformat()}
    if note:
        row["note"] = note[:300]
    try:
        db.table("contacts").update(row).eq("profile_key", key).execute()
    except Exception:
        # لو الجدول مابيقبلش "withdrawn" — نسجّلها skipped ومعاها السبب
        db.table("contacts").update({**row, "status": "skipped",
                                     "note": f"withdrawn: {note}"[:300]}) \
            .eq("profile_key", key).execute()


def tidy(page, db, withdraw_cap: int = WITHDRAW_PER_RUN) -> dict:
    """
    اقرا الدعوات المعلّقة في لينكدإن: اللي اختفى منها = قبل. واسحب
    اللي عدّى عليه 3 أسابيع من غير رد، الأقدم الأول، بسقف لكل تشغيلة.
    """
    sent = invites.read_sent(page)
    keys = {it["profile_key"] for it in sent["items"]}
    accepted = 0
    if sent["complete"]:
        day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        rows = db.table("contacts").select("profile_key,invited_at") \
            .eq("status", "pending").execute().data
        for r in rows:
            if r["profile_key"] not in keys and (r.get("invited_at") or "") < day_ago:
                _set_status(db, r["profile_key"], "accepted")
                accepted += 1
    else:
        print(f"   (الدعوات ماتحمّلتش كلها: {len(sent['items'])} من {sent['total']} — "
              "القبول مش هيتحسب المرة دي)")

    # بنسحب بس اللي البرنامج بعته — 136 من 287 معلّقة يوم 4 ديسمبر ماكانوش
    # في الجدول (بعتّهم إنت بنفسك أو من حتة تانية)، ودول مش بتوعنا.
    ours = {r["profile_key"] for r in db.table("contacts").select("profile_key")
            .eq("status", "pending").execute().data}
    old = sorted((it for it in sent["items"]
                  if it["profile_key"] in ours
                  and (it["days"] or 0) >= invites.WITHDRAW_AFTER_DAYS),
                 key=lambda it: -(it["days"] or 0))
    withdrawn = 0
    for it in old[:max(withdraw_cap, 0)]:
        ok, why = invites.withdraw(page, it["name"])
        if ok:
            withdrawn += 1
            _set_status(db, it["profile_key"], "withdrawn", f"اتسحبت بعد {it['ago']}")
            print(f"   ↩ اتسحبت: {it['name'][:30]} ({it['ago']})")
        else:
            print(f"   · ماتسحبتش: {it['name'][:30]} — {why}")
        session.human_pause(4, 9)
    print(f"   📬 معلّق {len(sent['items'])} · قبلوا {accepted} · اتسحب {withdrawn} · "
          f"قديم فاضل {max(len(old) - withdrawn, 0)}")
    return {"pending": len(sent["items"]), "accepted": accepted, "withdrawn": withdrawn,
            "old_left": max(len(old) - withdrawn, 0), "complete": sent["complete"]}


def show_stats(db) -> None:
    rows = db.table("contacts").select("status,kind:headline,invited_at").execute().data
    allowed, week, day = budget_left(db)
    print(f"\nجهات الاتصال: {len(rows)}")
    for st in ("pending", "accepted", "failed", "skipped"):
        n = sum(1 for r in rows if r["status"] == st)
        if n:
            print(f"   {st:<10}{n}")
    print(f"\nالميزانية:")
    print(f"   الأسبوع  {WEEKLY_BUDGET - week}/{WEEKLY_BUDGET} مستهلك · "
          f"{week} متبقي")
    print(f"   اليوم    {DAILY_BUDGET - day}/{DAILY_BUDGET} مستهلك · "
          f"{day} متبقي")
    print(f"   التشغيلة دي تقدر تبعت {allowed}")

    pend = [r for r in rows if r["status"] == "pending"]
    acc = [r for r in rows if r["status"] == "accepted"]
    if pend or acc:
        rate = len(acc) / max(len(pend) + len(acc), 1) * 100
        print(f"\n   نسبة القبول: {rate:.0f}%  ({len(acc)} من "
              f"{len(pend) + len(acc)})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true", help="تسجيل الدخول مرة واحدة")
    ap.add_argument("--send", action="store_true", help="ابعت فعلاً")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--limit", type=int, default=PER_RUN)
    ap.add_argument("--tidy", action="store_true",
                    help="بس: سجّل القبول واسحب القديم (من غير دعوات جديدة)")
    args = ap.parse_args()

    if args.login:
        return 0 if session.login_flow() else 1

    db = get_client()

    if args.stats:
        show_stats(db)
        return 0

    allowed, week, day = budget_left(db)
    allowed = min(allowed, args.limit)
    if allowed <= 0 and not args.tidy:
        print(f"الميزانية خلصت — الأسبوع {week} متبقي · اليوم {day} متبقي")
        return 0

    companies = target_companies(db)
    if not companies:
        print("مفيش شركات ليها سلاج LinkedIn.")
        print("ضيف linkedin_slug في جدول companies — الجزء اللي في")
        print("linkedin.com/company/<slug>/")
        return 0

    print(f"🔗 الميزانية: {allowed} دعوة · الأسبوع {week} · اليوم {day}")
    print(f"   الشركات: {', '.join(c['name'] for c in companies)}\n")

    started = datetime.now(timezone.utc)
    sent = failed = 0
    blocked = ""

    with session.browser(headless=False) as page:
        if not session.logged_in(page):
            print("❌ مفيش جلسة. شغّل: python -m src.connect --login")
            return 1

        tidied = {}
        if args.send or args.tidy:
            try:
                tidied = tidy(page, db)
            except Blocked as b:
                print(f"\n🛑 {b}\n   وقفنا. ماتشغّلش تاني النهاردة.")
                return 1
            except Exception as exc:
                print(f"   (ترتيب الدعوات اتخطّى — {type(exc).__name__}: {str(exc)[:80]})")
            if args.tidy:
                return 0

        try:
            candidates = gather(page, db, companies, allowed)
        except Blocked as b:
            print(f"\n🛑 {b}\n   وقفنا. ماتشغّلش تاني النهاردة.")
            return 1

        if not candidates:
            print("مفيش مرشحين جداد.")
            return 0

        print(f"👥 {len(candidates)} مرشح جديد\n")
        picks = candidates[:allowed]

        for i, p in enumerate(picks, 1):
            tag = {"recruiter": "🎯", "leader": "⭐", "peer": "👤"}[p["kind"]]
            label = f"{tag} {(p['name'] or '?')[:24]:<26}{(p['headline'] or '')[:42]}"

            if not args.send:
                print(f"   {label}")
                continue

            try:
                # نرجع للصفحة اللي الكارت فيها. الزرار جوّه الكارت
                # والـ aria فيه الاسم — نطاق بنيوي مفيش فيه لبس.
                if page.url.split("#")[0] != p["page"]:
                    page.goto(p["page"], wait_until="domcontentloaded",
                              timeout=30_000)
                    session.human_pause(4, 7)
                    # الكارت ممكن يكون تحت — نعيد السحب عشان الزرار
                    # يبقى موجود في الـ DOM
                    people.company_people(
                        page, p["source"].split(":")[1], want=25,
                        keywords=p["page"].split("keywords=")[-1]
                        if "keywords=" in p["page"] else "")
                ok, why = people.invite_from_card(page, p)
            except Blocked as b:
                blocked = str(b)
                print(f"\n🛑 {b}")
                print("   وقفنا في النص. اللي اتبعت اتسجّل.")
                break

            if ok:
                sent += 1
                record(db, p, "pending")
                print(f"   ✅ {label}")
            else:
                failed += 1
                record(db, p, "skipped", why)
                print(f"   ·  {label}  ({why})")

            if i < len(picks):
                session.human_pause(25, 70)
                if i % PAUSE_EVERY == 0:
                    print("   (وقفة)")
                    session.long_pause()

    if not args.send:
        print(f"\n(معاينة — مفيش إرسال. ضيف --send لما تكون جاهز)")
        return 0

    print(f"\n📊 اتبعت {sent} · اتخطى {failed}")

    try:
        db.table("agent_runs").insert({
            "component": "connect",
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "status": "failed" if blocked else ("partial" if failed else "ok"),
            "items_seen": len(picks),
            "items_new": sent,
            "detail": {"sent": sent, "skipped": failed, "blocked": blocked, **tidied,
                       "week_left": week - sent, "day_left": day - sent},
        }).execute()
    except Exception as exc:
        print(f"(تحذير: مقدرتش أسجّل التشغيلة — {exc})")

    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
