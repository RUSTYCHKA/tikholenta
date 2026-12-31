"""Доменные модели Тихоленты."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SourceTier(str, Enum):
    """Уровень доверия к источнику."""

    A = "A"  # официальный первоисточник
    B = "B"  # качественное медиа
    C = "C"  # массовое издание / агрегатор (только лид)
    D = "D"  # домен вне реестра


TRUSTED_TIERS = (SourceTier.A, SourceTier.B)


class SourceConfig(BaseModel):
    id: str
    name: str
    rss: str
    domain: str
    tier: SourceTier = SourceTier.B
    active: bool = True


class Article(BaseModel):
    id: str
    source_id: str
    source_name: str
    domain: str
    tier: SourceTier = SourceTier.D
    url: str
    title: str
    summary: str = ""
    published_at: datetime | None = None
    fetched_at: datetime = Field(default_factory=utcnow)
    content_hash: str = ""


class Story(BaseModel):
    id: str
    title: str
    article_ids: list[str] = Field(default_factory=list)
    status: str = "new"
    verification: str | None = None
    importance: float = 0.0
    created_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)


class EvidenceItem(BaseModel):
    provider: str
    title: str
    url: str
    source: str = ""
    domain: str = ""
    snippet: str = ""
    published_at: datetime | None = None


Entailment = Literal["supports", "contradicts", "neutral"]


class ClaimEvidence(EvidenceItem):
    tier: SourceTier = SourceTier.D
    entailment: Entailment = "neutral"
    independent_group: str | None = None


class StoryVerification(BaseModel):
    status: Literal[
        "verified_official",
        "verified_corroborated",
        "single_source",
        "insufficient",
    ]
    official: bool = False
    independent_sources: list[str] = Field(default_factory=list)
    independent_groups: int = 0
    reason: str = ""


class ClaimCheck(BaseModel):
    claim: str
    status: Literal["supported", "contradicted", "insufficient"]
    confidence: float = 0.0
    supporting_groups: int = 0
    contradicting_groups: int = 0
    official_support: bool = False
    missing_numbers: list[str] = Field(default_factory=list)
    note: str = ""
    evidence: list[ClaimEvidence] = Field(default_factory=list)
