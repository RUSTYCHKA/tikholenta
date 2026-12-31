"""Проверка фактов: независимость источников, числа, вердикт по утверждению.

Политика вердикта детерминированная (не «мнение LLM»):
- supported: официальный первоисточник (tier A) ИЛИ >= 2 независимых источника
  tier A/B, и все числа из утверждения найдены в подтверждающих доказательствах;
- contradicted: официальное опровержение ИЛИ >= 2 независимых опровержения A/B;
- insufficient: всего один источник, только C-домены или доказательств нет.
"""
from __future__ import annotations

import re

from .models import (
    TRUSTED_TIERS,
    Article,
    ClaimCheck,
    ClaimEvidence,
    SourceTier,
    StoryVerification,
)
from .sources import SourceRegistry, normalize_domain

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.UNICODE)
_DATE_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


# ---------------------------------------------------------------------------
# Числа
# ---------------------------------------------------------------------------
def canonical_numbers(text: str) -> set[str]:
    """Вытащить числа в каноническом виде. Числовые даты (31.12.2026) пропускаются."""
    if not text:
        return set()
    cleaned = _DATE_RE.sub(" ", text)
    out: set[str] = set()
    for raw in _NUMBER_RE.findall(cleaned):
        value = float(raw.replace(",", "."))
        out.add(str(int(value)) if value.is_integer() else format(value, "g"))
    return out


def missing_numbers(claim: str, evidence_texts: list[str]) -> list[str]:
    """Числа из утверждения, которых нет ни в одном доказательстве."""
    claimed = canonical_numbers(claim)
    if not claimed:
        return []
    available: set[str] = set()
    for text in evidence_texts:
        available |= canonical_numbers(text)
    return sorted(claimed - available)


# ---------------------------------------------------------------------------
# Независимость источников
# ---------------------------------------------------------------------------
def _shingles(text: str, k: int = 4) -> set[tuple[str, ...]]:
    words = _WORD_RE.findall((text or "").lower())
    if not words:
        return set()
    if len(words) < k:
        return {tuple(words)}
    return {tuple(words[i : i + k]) for i in range(len(words) - k + 1)}


def text_similarity(a: str, b: str, *, k: int = 4) -> float:
    """Jaccard по словесным шинглам — для поиска перепечаток."""
    sa, sb = _shingles(a, k), _shingles(b, k)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def independent_groups(articles: list[Article], *, reprint_threshold: float = 0.55) -> list[list[Article]]:
    """Сгруппировать статьи так, чтобы перепечатки и один домен считались одним источником."""
    groups: list[list[Article]] = []
    for article in articles:
        text = f"{article.title} {article.summary}"
        placed = False
        for group in groups:
            rep = group[0]
            same_domain = normalize_domain(article.domain) == normalize_domain(rep.domain)
            same_text = text_similarity(text, f"{rep.title} {rep.summary}", k=4) >= reprint_threshold
            if same_domain or same_text:
                group.append(article)
                placed = True
                break
        if not placed:
            groups.append([article])
    return groups


def assess_story_articles(
    articles: list[Article],
    registry: SourceRegistry | None = None,
    *,
    reprint_threshold: float = 0.55,
) -> StoryVerification:
    """Оценить, насколько сюжет подтверждён по набору статей.

    Если передан registry, tier определяется по домену (для внешних статей);
    иначе используется tier, проставленный при ингесте.
    """
    def tier_of(article: Article) -> SourceTier:
        if registry is not None:
            return registry.tier_for_domain(article.domain)
        return article.tier

    eligible = [a for a in articles if tier_of(a) in TRUSTED_TIERS]
    groups = independent_groups(eligible, reprint_threshold=reprint_threshold)

    domains: list[str] = []
    for group in groups:
        for a in group:
            d = normalize_domain(a.domain)
            if d not in domains:
                domains.append(d)

    official = any(tier_of(a) is SourceTier.A for a in eligible)
    count = len(groups)

    if count == 0:
        return StoryVerification(
            status="insufficient",
            official=False,
            independent_groups=0,
            independent_sources=[],
            reason="Нет источников доверенного уровня (A/B)",
        )
    if official:
        return StoryVerification(
            status="verified_official",
            official=True,
            independent_groups=count,
            independent_sources=domains,
            reason="Есть официальный первоисточник",
        )
    if count >= 2:
        return StoryVerification(
            status="verified_corroborated",
            official=False,
            independent_groups=count,
            independent_sources=domains,
            reason=f"Подтверждено {count} независимыми источниками",
        )
    return StoryVerification(
        status="single_source",
        official=False,
        independent_groups=1,
        independent_sources=domains,
        reason="Только один независимый источник",
    )


# ---------------------------------------------------------------------------
# Проверка утверждений
# ---------------------------------------------------------------------------
def _evidence_text(e: ClaimEvidence) -> str:
    return f"{e.title} {e.snippet}".strip()


def ensure_independent_groups(
    evidence: list[ClaimEvidence], *, reprint_threshold: float = 0.55
) -> list[ClaimEvidence]:
    """Проставить independent_group там, где его нет (домен + перепечатки)."""
    prepared = [e.model_copy() for e in evidence]
    representatives: list[tuple[str, str, str]] = []  # (group_id, domain, text)
    for item in prepared:
        if item.independent_group:
            representatives.append((item.independent_group, normalize_domain(item.domain), _evidence_text(item)))
            continue
        domain = normalize_domain(item.domain)
        text = _evidence_text(item)
        group_id: str | None = None
        for existing_group, existing_domain, existing_text in representatives:
            if (domain and domain == existing_domain) or text_similarity(text, existing_text) >= reprint_threshold:
                group_id = existing_group
                break
        if group_id is None:
            group_id = domain or item.url or f"group-{len(representatives)}"
            representatives.append((group_id, domain, text))
        item.independent_group = group_id
    return prepared


def aggregate_claim_verdict(
    claim: str,
    evidence: list[ClaimEvidence],
    *,
    min_independent: int = 2,
    reprint_threshold: float = 0.55,
) -> ClaimCheck:
    """Детерминированная политика вердикта по утверждению."""
    prepared = ensure_independent_groups(evidence, reprint_threshold=reprint_threshold)
    trusted = [e for e in prepared if e.tier in TRUSTED_TIERS]
    supporting = [e for e in trusted if e.entailment == "supports"]
    contradicting = [e for e in trusted if e.entailment == "contradicts"]

    support_groups = {e.independent_group or normalize_domain(e.domain) for e in supporting}
    contra_groups = {e.independent_group or normalize_domain(e.domain) for e in contradicting}
    official_support = any(e.tier is SourceTier.A for e in supporting)
    official_contra = any(e.tier is SourceTier.A for e in contradicting)

    missing = missing_numbers(claim, [_evidence_text(e) for e in supporting]) if supporting else []

    base = dict(
        claim=claim,
        supporting_groups=len(support_groups),
        contradicting_groups=len(contra_groups),
        official_support=official_support,
        missing_numbers=missing,
        evidence=prepared,
    )

    if official_contra or len(contra_groups) >= min_independent:
        note = "Есть опровергающие доказательства доверенного уровня"
        if supporting:
            note += "; есть и подтверждения — показан конфликт"
        return ClaimCheck(status="contradicted", confidence=0.9, note=note, **base)

    if official_support or len(support_groups) >= min_independent:
        if missing:
            return ClaimCheck(
                status="insufficient",
                confidence=0.4,
                note="Подтверждение есть, но числа не найдены в доказательствах: " + ", ".join(missing),
                **base,
            )
        confidence = 0.95 if official_support else 0.85
        reason = "официальный первоисточник" if official_support else f"{len(support_groups)} независимых источника"
        return ClaimCheck(status="supported", confidence=confidence, note=f"Подтверждено: {reason}", **base)

    if supporting or contradicting:
        note = "Доказательств недостаточно: нужен официальный источник или минимум два независимых"
        if missing:
            note += "; числа не найдены: " + ", ".join(missing)
        return ClaimCheck(status="insufficient", confidence=0.4, note=note, **base)

    return ClaimCheck(
        status="insufficient",
        confidence=0.2,
        note="Доказательств не найдено",
        **base,
    )
