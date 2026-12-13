"""
الـhumanizer من Jakeschincariol/linkedin-agent-skill (skills/li-human)،
رخصة MIT (LICENSE)، نسخة add2c23. humanize.py وslop.json زي ما هم من غير
تعديل — لو حدّثتهم من الريبو، شغّل tests/test_humanizer.py.

بيستخدمه src.commenting: بيشيل الحروف المخفية والشرط الطويلة (—) من
الكومنت، ويرفض الكومنت لو فيه كلمة من قاموس الـAI (leverage, delve…)
أو شكل جملة آلي ("not just X, it's Y").
"""
