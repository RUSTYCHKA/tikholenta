from tikholenta.panic import assess_panic

CALM_HEADLINES = [
    "ЦБ повысил ключевую ставку до 16%",
    "Гололедица и сильный ветер ожидаются в Московском регионе до вечера пятницы",
    "На Урале приостановили эксплуатацию участка шахты «Восточная»",
    "В Москве простились с академиком РАН Юрием Бузиашвили",
    "В магазинах подешевел шоколад",
]


def test_calm_headlines_are_calm() -> None:
    for headline in CALM_HEADLINES:
        assessment = assess_panic(headline)
        assert assessment.level == "calm", (headline, assessment.flags)
        assert assessment.score < 0.25


def test_clickbait_headline_is_yellow() -> None:
    text = "ШОК!!! Россиян предупредили: названа дата, когда всех коснётся катастрофа"
    assessment = assess_panic(text)
    assert assessment.level == "yellow"
    assert assessment.score >= 0.5
    codes = {flag.code for flag in assessment.flags}
    assert {"shock", "caps", "exclamation", "catastrophe", "warned_public", "named_date"} <= codes


def test_rumor_markers_are_detected() -> None:
    assessment = assess_panic("По слухам, курс доллара вырастет вдвое")
    assert "rumor" in {flag.code for flag in assessment.flags}
    assert assessment.level in {"moderate", "yellow"}

    assessment = assess_panic("Источник сообщил, что министр уйдёт в отставку")
    assert "source_says" in {flag.code for flag in assessment.flags}


def test_question_and_ellipsis_are_mild_flags() -> None:
    question = assess_panic("Что будет с курсом рубля?")
    assert "question" in {f.code for f in question.flags}
    assert question.level == "calm"

    intrigue = assess_panic("В сети появилось видео...")
    codes = {f.code for f in intrigue.flags}
    assert "ellipsis" in codes and "leaked_online" in codes


def test_lowercase_colon_headline_has_no_false_shock() -> None:
    assessment = assess_panic("Шоколад подорожал на 10%")
    assert "shock" not in {f.code for f in assessment.flags}
    assert assessment.level == "calm"
