"""
الـhumanizer في الكومنتات (src/humanizer من linkedin-agent-skill).

clean() بيصلّح اللي يتصلّح من غير ما يغيّر المعنى (حروف مخفية، شرط).
check() بيرفض اللي محتاج إعادة كتابة (كلمة AI، شكل آلي).
"""
import pytest

from src import commenting as c


def test_em_dash_becomes_comma():
    assert c.clean("Shipping evals first — that is the real lesson") == \
        "Shipping evals first, that is the real lesson"


def test_invisible_chars_removed():
    raw = "Nice​ catch on the retry⁠ logic"
    assert c.clean(raw) == "Nice catch on the retry logic"


def test_curly_quotes_straightened_and_unwrapped():
    assert c.clean("“The cache key bug bit us too”") == "The cache key bug bit us too"


def test_url_untouched():
    assert "https://a.com/x—y" in c.clean("see https://a.com/x—y now please")


@pytest.mark.parametrize("body", [
    "This will leverage your eval pipeline nicely",
    "Robust retries saved our launch last week",
    "Let that sink in, the token bill halved",
    "It's not just caching, it's the whole retry layer",
])
def test_ai_words_and_shapes_rejected(body):
    ok, why = c.check(body, "en")
    assert not ok and why.startswith("شكله AI")


def test_allowed_technical_word_passes():
    ok, why = c.check("The Python ecosystem finally has decent eval tooling", "en")
    assert ok, why


def test_plain_specific_comment_passes():
    ok, why = c.check("Moving the retry into the queue cut our timeouts too", "en")
    assert ok, why


def test_arabic_comment_untouched():
    body = "مبروك على الوظيفة الجديدة في Valeo يا أحمد"
    assert c.clean(body) == body
    assert c.check(body, "ar")[0]


def test_vendored_lexicon_loaded():
    assert len(c.LEX["words"]) > 50 and c.LEX["structures"]
