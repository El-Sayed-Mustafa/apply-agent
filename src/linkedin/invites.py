"""
الدعوات اللي اتبعتت: مين لسه معلّق، ومين قبل، وسحب القديم.

ليه: لحد 4 ديسمبر 2026 مكانش في حاجة بتسجّل القبول — 305 دعوة في
الجدول "pending"، وفي لينكدإن نفسه 287 لسه معلّقين، يعني حوالي 6%
بس قبلوا. لينكدإن بيقيّد الحسابات اللي عندها دعوات معلّقة كتير بنسبة
قبول واطية، فالدعوة اللي عدّى عليها 3 أسابيع من غير رد بتتسحب.

صفحة الدعوات المرسلة (اتقاست 4 ديسمبر):
  · كل دعوة: لينك /in/<key>، و"Sent <N> <unit> ago"، و
    <a aria-label="Withdraw invitation sent to <الاسم>">
  · 10 في المرة؛ اللي بعدهم بيتحمّلوا لما آخر كارت يبقى قدّام الشاشة
  · العنوان فيه العدد الكامل: "People 287"
"""
from __future__ import annotations

import re

from . import session
from .people import profile_key
from .session import BASE

SENT_URL = f"{BASE}/mynetwork/invitation-manager/sent/"
WITHDRAW_AFTER_DAYS = 21

JS_SENT = r"""() => {
  const out = [];
  document.querySelectorAll('a[aria-label^="Withdraw invitation sent to"]').forEach(a => {
    let c = a;
    for (let i = 0; i < 10 && c; i++) {
      if (c.querySelector && c.querySelector('a[href*="/in/"]')) break;
      c = c.parentElement;
    }
    const link = c ? c.querySelector('a[href*="/in/"]') : null;
    const m = ((c && c.innerText) || '').match(/Sent ([^\n]*?) ago/);
    out.push({
      name: (a.getAttribute('aria-label') || '').replace(/^Withdraw invitation sent to\s*/, ''),
      href: link ? link.getAttribute('href') : '',
      ago: m ? m[1] : '',
    });
  });
  const total = ((document.querySelector('main') || document.body).innerText
                 .match(/People\s*\(?(\d[\d,]*)\)?/) || [])[1];
  return {items: out, total: total ? parseInt(total.replace(/,/g, '')) : null};
}"""

JS_MORE = r"""() => {
  const l = [...document.querySelectorAll('a[aria-label^="Withdraw invitation sent to"]')];
  if (l.length) l[l.length - 1].scrollIntoView({block: 'end'});
  return l.length;
}"""

_UNITS = {"second": 1 / 86400, "minute": 1 / 1440, "hour": 1 / 24, "day": 1,
          "week": 7, "month": 30, "year": 365}


def age_days(ago: str) -> float | None:
    """"3 weeks" → 21. "1 hour" → 0.04. مش مفهوم → None."""
    m = re.match(r"\s*(\d+|an?|one)\s+(second|minute|hour|day|week|month|year)s?\b", ago or "", re.I)
    if not m:
        return None
    n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
    return n * _UNITS[m.group(2).lower()]


def read_sent(page, max_rounds: int = 45) -> dict:
    """
    كل الدعوات المعلّقة. complete=True بس لو اتحمّلوا كلهم (العدد = اللي
    في العنوان) — من غيرها مانقدرش نقول "اللي مش ظاهر قبل".
    """
    page.goto(SENT_URL, wait_until="domcontentloaded", timeout=45_000)
    session.human_pause(5, 8)
    session.guard(page)
    last, still = -1, 0
    for _ in range(max_rounds):
        n = page.evaluate(JS_MORE)
        session.human_pause(1.5, 3)
        if n == last:
            still += 1
            if still >= 2:
                break
        else:
            still = 0
        last = n
    data = page.evaluate(JS_SENT)
    items = []
    for it in data["items"]:
        key = profile_key(it.get("href") or "")
        if key:
            items.append({**it, "profile_key": key, "days": age_days(it.get("ago") or "")})
    total = data.get("total")
    return {"items": items, "total": total,
            "complete": total is not None and len(items) >= total}


def withdraw(page, name: str) -> tuple[bool, str]:
    """اسحب دعوة واحدة: زرار الكارت، وبعده تأكيد النافذة."""
    link = page.locator(f'a[aria-label="Withdraw invitation sent to {name}"]').first
    try:
        if not link.count():
            return False, "الكارت مش ظاهر"
        link.scroll_into_view_if_needed(timeout=10_000)
        link.click(timeout=10_000)
    except Exception as exc:
        return False, f"زرار السحب: {type(exc).__name__}"
    session.human_pause(1.5, 3)
    # النافذة <dialog> عادية من غير role (اتقاست 4 ديسمبر)، وزرار التأكيد
    # جوّاها ليه نفس aria-label اللينك. فيها كمان "Cancel" و"Dismiss".
    try:
        confirm = page.locator(
            f'dialog[open] button[aria-label="Withdraw invitation sent to {name}"]').first
        confirm.click(timeout=10_000)
    except Exception as exc:
        try:
            page.keyboard.press("Escape")       # مانسيبش النافذة مفتوحة تقفل الباقي
        except Exception:
            pass
        return False, f"تأكيد السحب: {type(exc).__name__}"
    session.human_pause(2, 4)
    session.guard(page)
    return True, ""
