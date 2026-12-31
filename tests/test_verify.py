from tikholenta.models import Article, ClaimEvidence, SourceTier
from tikholenta.verify import (
    aggregate_claim_verdict,
    assess_story_articles,
    canonical_numbers,
    independent_groups,
    missing_numbers,
)


def make_article(domain: str, tier: SourceTier, title: str, summary: str = "") -> Article:
    return Article(
        id=f"{domain}-{abs(hash(title)) % 10000}",
        source_id=domain.split(".")[0],
        source_name=domain,
        domain=domain,
        tier=tier,
        url=f"https://{domain}/{abs(hash(title)) % 10000}",
        title=title,
        summary=summary,
    )


def evidence(
    domain: str,
    tier: SourceTier,
    entailment: str,
    title: str,
    snippet: str = "",
    group: str | None = None,
) -> ClaimEvidence:
    return ClaimEvidence(
        provider="test",
        title=title,
        url=f"https://{domain}/news",
        source=domain,
        domain=domain,
        snippet=snippet,
        tier=tier,
        entailment=entailment,  # type: ignore[arg-type]
        independent_group=group,
    )


# --------------------------------------------------------------------- numbers
def test_canonical_numbers_strips_dates_and_normalizes() -> None:
    assert canonical_numbers("31.12.2026 ставка 16,5% и ещё 20") == {"16.5", "20"}
    assert canonical_numbers("без чисел") == set()


def test_missing_numbers() -> None:
    assert missing_numbers("Ставка 16% с 2026 года", ["ЦБ поднял ставку до 16% в 2026 году"]) == []
    assert missing_numbers("Ставка 20%", ["ЦБ поднял ставку до 16%"]) == ["20"]
    assert missing_numbers("Без чисел", []) == []


# ----------------------------------------------------------------------- story
def test_official_source_is_verified_official() -> None:
    articles = [make_article("cbr.ru", SourceTier.A, "Банк России повысил ключевую ставку до 16%")]
    result = assess_story_articles(articles)
    assert result.status == "verified_official"
    assert result.official is True
    assert result.independent_sources == ["cbr.ru"]


def test_two_independent_media_are_corroborated() -> None:
    articles = [
        make_article("tass.ru", SourceTier.B, "ЦБ повысил ключевую ставку до 16 процентов", "Регулятор поднял ставку."),
        make_article("interfax.ru", SourceTier.B, "Банк России увеличил ставку до 16%", "Решение принято на заседании."),
    ]
    result = assess_story_articles(articles)
    assert result.status == "verified_corroborated"
    assert result.independent_groups == 2
    assert set(result.independent_sources) == {"tass.ru", "interfax.ru"}


def test_reprints_count_as_one_source() -> None:
    text = "ЦБ повысил ключевую ставку до 16 процентов"
    articles = [
        make_article("tass.ru", SourceTier.B, text, "Банк России поднял ставку."),
        make_article("interfax.ru", SourceTier.B, text, "Банк России поднял ставку."),
    ]
    assert len(independent_groups(articles)) == 1
    result = assess_story_articles(articles)
    assert result.status == "single_source"


def test_tabloid_does_not_corroborate() -> None:
    articles = [
        make_article("tass.ru", SourceTier.B, "ЦБ повысил ставку до 16%", "Решение регулятора."),
        make_article("lenta.ru", SourceTier.C, "ЦБ резко поднял ставку до 16%", "Подробности."),
    ]
    result = assess_story_articles(articles)
    assert result.status == "single_source"
    assert result.independent_sources == ["tass.ru"]


def test_unknown_domain_is_insufficient() -> None:
    articles = [make_article("unknown-blog.example", SourceTier.D, "ЦБ повысил ставку")]
    result = assess_story_articles(articles)
    assert result.status == "insufficient"
    assert result.independent_groups == 0


# ---------------------------------------------------------------------- claims
CLAIM = "ЦБ повысил ключевую ставку до 16%"


def test_claim_supported_by_official() -> None:
    result = aggregate_claim_verdict(CLAIM, [evidence("cbr.ru", SourceTier.A, "supports", "Ставка повышена до 16%")])
    assert result.status == "supported"
    assert result.confidence == 0.95
    assert result.official_support is True


def test_claim_supported_by_two_media() -> None:
    result = aggregate_claim_verdict(
        CLAIM,
        [
            evidence("tass.ru", SourceTier.B, "supports", "ЦБ поднял ставку до 16%"),
            evidence("rbc.ru", SourceTier.B, "supports", "Банк России повысил ставку до 16%"),
        ],
    )
    assert result.status == "supported"
    assert result.supporting_groups == 2
    assert result.confidence == 0.85


def test_claim_needs_two_independent_sources() -> None:
    one = aggregate_claim_verdict(CLAIM, [evidence("tass.ru", SourceTier.B, "supports", "ЦБ поднял ставку до 16%")])
    assert one.status == "insufficient"


def test_claim_reprints_do_not_corroborate() -> None:
    text = "ЦБ поднял ставку до 16%"
    result = aggregate_claim_verdict(
        CLAIM,
        [
            evidence("tass.ru", SourceTier.B, "supports", text),
            evidence("interfax.ru", SourceTier.B, "supports", text),
        ],
    )
    assert result.status == "insufficient"
    assert result.supporting_groups == 1


def test_claim_contradicted_by_official() -> None:
    result = aggregate_claim_verdict(CLAIM, [evidence("cbr.ru", SourceTier.A, "contradicts", "Ставка осталась на уровне 14%")])
    assert result.status == "contradicted"


def test_claim_missing_numbers_is_not_supported() -> None:
    result = aggregate_claim_verdict(
        "ЦБ повысил ключевую ставку до 20%",
        [evidence("cbr.ru", SourceTier.A, "supports", "Ставка повышена до 16%")],
    )
    assert result.status == "insufficient"
    assert result.missing_numbers == ["20"]


def test_tabloid_evidence_is_ignored() -> None:
    result = aggregate_claim_verdict(CLAIM, [evidence("lenta.ru", SourceTier.C, "supports", "ЦБ поднял ставку до 16%")])
    assert result.status == "insufficient"
    assert result.supporting_groups == 0
