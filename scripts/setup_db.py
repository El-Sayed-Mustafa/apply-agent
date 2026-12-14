"""
بناء الداتابيز في مشروع Supabase جديد — كل ملفات sql/ بالترتيب.

    python scripts/setup_db.py

محتاج في .env:  SUPABASE_URL  و  SUPABASE_ACCESS_TOKEN
(التوكن من supabase.com/dashboard/account/tokens).

اتعمل 14 ديسمبر لما المشروع القديم اتقفل (الداتابيز عدّت 500MB)
واتنقلنا لمشروع مجاني جديد من الصفر. آمن لو اتشغّل تاني: كل الملفات
بتستخدم "if not exists" / "or replace".
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def project_ref(url: str) -> str:
    m = re.match(r"https://([a-z0-9]+)\.supabase\.co", url or "")
    if not m:
        raise SystemExit("SUPABASE_URL مش مظبوط في .env")
    return m.group(1)


def run(ref: str, token: str, sql: str) -> tuple[bool, str]:
    r = requests.post(f"https://api.supabase.com/v1/projects/{ref}/database/query",
                      headers={"Authorization": f"Bearer {token}"},
                      json={"query": sql}, timeout=300)
    return r.ok, r.text[:400]


def main() -> int:
    ref = project_ref(os.getenv("SUPABASE_URL", ""))
    token = os.getenv("SUPABASE_ACCESS_TOKEN", "")
    if not token:
        raise SystemExit("SUPABASE_ACCESS_TOKEN ناقص في .env")
    files = sorted((ROOT / "sql").glob("*.sql"))
    bad = 0
    for f in files:
        ok, msg = run(ref, token, f.read_text(encoding="utf-8"))
        print(("✅" if ok else "❌"), f.name, "" if ok else msg)
        bad += not ok
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
