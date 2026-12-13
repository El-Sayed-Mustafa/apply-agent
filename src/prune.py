"""
تنضيف جدول jobs — خطوة في التشغيلة اليومية.

  python -m src.prune            → امسح ونضّف (الدالة prune_jobs في sql/009)
  python -m src.prune --dry-run  → قول هيعمل إيه من غير ما يمسح

ليه: يوم 13 ديسمبر Supabase قفل المشروع كله (exceed_db_size_quota)
لأن jobs وصل 1.14GB والحد المجاني 500MB. حوالي 23 ألف وظيفة جديدة في
الأسبوع، و95% منها بتترفض في الفلتر — ومكانش فيه حاجة بتمسح.

اللي ليها تقييم أو تقديم أو اتبعتت على تليجرام مابتتلمسش (شوف sql/009).
المساحة اللي بتفضى Postgres بيعيد استخدامها، فالجدول بيبطّل يكبر.
"""
from __future__ import annotations

import argparse
import os

from dotenv import load_dotenv

from .main import get_client

load_dotenv()

STALE_DAYS = int(os.getenv("PRUNE_STALE_DAYS", "14"))
STRIP_DAYS = int(os.getenv("PRUNE_STRIP_DAYS", "14"))
BATCH = int(os.getenv("PRUNE_BATCH", "20000"))
MAX_BATCHES = 20


def prune(db, stale_days: int = STALE_DAYS, strip_days: int = STRIP_DAYS,
          batch: int = BATCH) -> dict:
    """نادي prune_jobs لحد ما مايلاقيش حاجة. رجّع المجموع."""
    total = {"deleted": 0, "stripped": 0}
    for _ in range(MAX_BATCHES):
        res = db.rpc("prune_jobs", {"stale_days": stale_days,
                                    "strip_days": strip_days,
                                    "max_rows": batch}).execute()
        got = res.data or {}
        total["deleted"] += int(got.get("deleted") or 0)
        total["stripped"] += int(got.get("stripped") or 0)
        if (got.get("deleted") or 0) < batch and (got.get("stripped") or 0) < batch:
            break
    return total


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        print(f"هيمسح اللي مااتشافتش من {STALE_DAYS} يوم، ويشيل الوصف من اللي "
              f"عدّى عليها {STRIP_DAYS} يوم — من غير اللي ليها تقييم أو تقديم.")
        return 0

    total = prune(get_client())
    print(f"🧹 اتمسح {total['deleted']} وظيفة قديمة، "
          f"واتشال الوصف من {total['stripped']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
