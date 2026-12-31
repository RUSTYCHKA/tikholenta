"""Реестр источников: загрузка YAML и определение уровня доверия по домену."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .models import SourceConfig, SourceTier

DEFAULT_SOURCES_PATH = "config/sources.yaml"


def load_sources(path: str | os.PathLike[str] | None = None) -> list[SourceConfig]:
    """Загрузить список источников из YAML.

    По умолчанию берётся путь из переменной TIKHOLENTA_SOURCES или
    config/sources.yaml относительно текущего каталога.
    """
    p = Path(path or os.environ.get("TIKHOLENTA_SOURCES", DEFAULT_SOURCES_PATH))
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return [SourceConfig.model_validate(item) for item in data.get("sources", [])]


def normalize_domain(domain_or_url: str) -> str:
    """Вернуть домен в нижнем регистре без www и схемы."""
    value = (domain_or_url or "").strip().lower()
    if "://" in value:
        value = urlparse(value).netloc
    value = value.split("/")[0].split(":")[0]
    return value.removeprefix("www.")


class SourceRegistry:
    """Реестр источников с определением tier по домену."""

    def __init__(self, sources: list[SourceConfig]):
        self.sources = {s.id: s for s in sources}
        self.by_domain = {normalize_domain(s.domain): s for s in sources}

    @classmethod
    def from_yaml(cls, path: str | os.PathLike[str] | None = None) -> "SourceRegistry":
        return cls(load_sources(path))

    def source_for_domain(self, domain_or_url: str) -> SourceConfig | None:
        domain = normalize_domain(domain_or_url)
        if not domain:
            return None
        found = self.by_domain.get(domain)
        if found:
            return found
        # поддомены известного домена (news.rbc.ru -> rbc.ru)
        for known, source in self.by_domain.items():
            if domain.endswith("." + known):
                return source
        return None

    def tier_for_domain(self, domain_or_url: str) -> SourceTier:
        source = self.source_for_domain(domain_or_url)
        return source.tier if source else SourceTier.D
