"""
مجمّع مفاتيح Gemini.

الحصة اليومية بتتقاس **لكل مفتاح لوحده**، فكل مفتاح زيادة = حصة
يوم كاملة زيادة. القيد الحقيقي في المنظومة هو الحصة مش الذكاء:
تشغيلة واحدة رجعت 13 فشل من 14 منشور، وكلها 429 — مش حكم غلط.

الشكل هنا مقصود إنه **بديل مباشر** لـ`genai.Client`. الكود اللي
بينده الموديل مالوش دعوة بالمفاتيح خالص:

    client = genai_pool.client()
    client.models.generate_content(model=..., contents=..., config=...)

الفرق إن النداء ده بيلف على المفاتيح لوحده. وده مهم لإن منطق
إعادة المحاولة في `scoring` اتكتب كويس ومختبَر — مكنش ينفع
نعيد كتابته في أربع أماكن عشان نضيف تدوير.

التمييز اللي كل حاجة بتتبنى عليه:

  · 429 PerDay    → المفتاح ده مات النهاردة لهذا الموديل. علّمه
                    وماترجعلوش تاني في التشغيلة دي.
  · 429 PerMinute → المفتاح لسه عايش، بس مزنوق دلوقتي. جرّب مفتاح
                    تاني على طول — أرخص من إننا نستنى.
  · 401 / مفتاح باطل → المفتاح ده مش هيشتغل على أي موديل. علّمه وكمّل
                    بالباقيين (8 ديسمبر: GEMINI_API_KEY_5 بقى باطل، وكل وظيفة
                    وقعت عليه كانت بتفشل — 7 من 8 في تشغيلة، و17 في تانية).
"""
from __future__ import annotations

import os
import re

# الترتيب مقصود: المفتاح الأساسي الأول، وبعدين الإضافيين بالرقم.
KEY_VARS = ["GEMINI_API_KEY"] + [f"GEMINI_API_KEY_{i}" for i in range(2, 11)]

_DAILY = re.compile(r"PerDay|per day|GenerateRequestsPerDayPerProject", re.I)

# أقصى انتظار لنداء واحد. من غيره النداء بيستنى للأبد: يوم 13 نوفمبر
# طلب "ping" بتوكن واحد فضل معلّق أكتر من 60 ثانية، والتقييم وقف ربع
# ساعة عند تاني وظيفة — ومهلة التشغيلة ما بتتفحصش غير بين الوظايف.
TIMEOUT_MS = int(os.getenv("GEMINI_TIMEOUT_MS", "40000"))

# أخطاء مؤقتة تستاهل إعادة المحاولة. الانتظار اللي خلص من غير رد
# منها: نفس الطلب بعدها بثواني بيرد في ثانية.
_TRANSIENT = ("429", "503", "500", "504", "UNAVAILABLE", "DEADLINE_EXCEEDED",
              "timed out", "Timeout")
# 504 DEADLINE_EXCEEDED = المهلة خلصت عند جوجل نفسه (المهلة بتتبعت معاه)
_TIMEOUT = ("timed out", "Timeout", "DEADLINE_EXCEEDED")

# المفتاح نفسه مرفوض (اتمسح، اتقفل، أو اتنسخ غلط) — مش الطلب
_INVALID = re.compile(r"\b401\b|UNAUTHENTICATED|API_KEY_INVALID|API key not valid|"
                      r"API key expired", re.I)


def is_transient(msg: str) -> bool:
    return any(c in (msg or "") for c in _TRANSIENT)


def is_invalid_key(msg: str) -> bool:
    return bool(_INVALID.search(msg or ""))


def keys() -> list[str]:
    """كل المفاتيح الموجودة، بالترتيب، من غير تكرار."""
    out, seen = [], set()
    for var in KEY_VARS:
        k = (os.getenv(var) or "").strip()
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def is_daily(msg: str) -> bool:
    """
    الفرق بين "المفتاح مات النهاردة" و"مزنوق دقيقة".

    من غير التمييز ده، مفتاح خلصت حصته بيتجرّب تاني كل نداء،
    وتلات مفاتيح شغالة بتتحرق على انتظار مفتاح ميّت.
    """
    return bool(_DAILY.search(msg or ""))


class _Models:
    """بيلبس شكل `client.models` عشان النداء يفضل زي ما هو."""

    def __init__(self, pool: "Pool") -> None:
        self._pool = pool

    def generate_content(self, *, model: str, contents, config=None):
        return self._pool._run(model, contents, config)


class Pool:
    """عميل بيلف على أكتر من مفتاح."""

    def __init__(self, api_keys: list[str] | None = None) -> None:
        self._keys = api_keys if api_keys is not None else keys()
        if not self._keys:
            raise RuntimeError("مفيش GEMINI_API_KEY")
        self._clients: dict[str, object] = {}
        # (مفتاح، موديل) خلصت حصته اليومية
        self._dead: set[tuple[str, str]] = set()
        # مفاتيح مرفوضة على كل الموديلات
        self._bad: set[str] = set()
        self.models = _Models(self)

    # ── داخلي ──────────────────────────────────────────────────────────

    def _client(self, key: str):
        if key not in self._clients:
            from google import genai
            from google.genai import types
            self._clients[key] = genai.Client(
                api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_MS))
        return self._clients[key]

    def _live(self, model: str) -> list[str]:
        return [k for k in self._keys if k not in self._bad and (k, model) not in self._dead]

    def _no_live_key(self, model: str) -> RuntimeError:
        if all(k in self._bad for k in self._keys):
            return RuntimeError(f"401 UNAUTHENTICATED: كل المفاتيح ({len(self._keys)}) مرفوضة")
        return RuntimeError(
            f"429 RESOURCE_EXHAUSTED PerDay: كل المفاتيح ({len(self._keys)}) "
            f"خلصت حصتها اليومية على {model}")

    def _run(self, model: str, contents, config):
        live = self._live(model)
        if not live:
            # "429 … PerDay" عن قصد: ده الشكل اللي scoring._is_daily_quota
            # وharvest.extract بيعرفوه فينطّوا للموديل اللي بعده. من غيره
            # الرسالة كانت بتتقرا "غلط دائم" والوظيفة بتفشل من غير ما
            # تتجرب على باقي الموديلات (GitHub، 17 نوفمبر: 17 فشل من 20
            # والموديلين التانيين لسه فيهم حصة).
            raise self._no_live_key(model)

        last: Exception | None = None
        for key in live:
            try:
                return self._client(key).models.generate_content(
                    model=model, contents=contents, config=config)
            except Exception as exc:
                msg = str(exc)
                last = exc

                if is_daily(msg):
                    self._dead.add((key, model))
                    continue

                # مفتاح باطل: مش هيتصلّح في التشغيلة دي، والباقيين شغالين
                if is_invalid_key(msg):
                    self._bad.add(key)
                    continue

                # الانتظار خلص: الموديل نفسه بطيء دلوقتي، مش المفتاح —
                # تجربة باقي المفاتيح بتضرب المهلة في 5. اللي فوق يقرر.
                if any(c in msg for c in _TIMEOUT):
                    raise

                # مزنوق بالدقيقة → مفتاح تاني أرخص من الانتظار
                if is_transient(msg):
                    continue

                # غلط دائم (مفتاح باطل، طلب غلط) — التدوير مش هيصلّحه
                raise

        assert last is not None
        # الدورة خلّصت كل المفاتيح: لو مفيش ولا واحد عايش للموديل ده،
        # قول "الحصة خلصت" مش آخر غلط — وإلا مفتاح باطل في الآخر بيخبّي
        # إن الباقيين خلصوا، والتقييم مابينطّش للموديل اللي بعده
        # (9 ديسمبر على الـPC: الأربعة خلصوا على 3.6-flash والوظيفة فشلت بـ401).
        if not self._live(model):
            raise self._no_live_key(model) from last
        raise last

    # ── للعرض ──────────────────────────────────────────────────────────

    def alive(self, model: str) -> int:
        return sum(1 for k in self._keys if k not in self._bad and (k, model) not in self._dead)

    def __len__(self) -> int:
        return len(self._keys)


def client(api_keys: list[str] | None = None) -> Pool:
    """بديل مباشر لـ`genai.Client(api_key=...)`."""
    return Pool(api_keys)
