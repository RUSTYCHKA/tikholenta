"""Анти-паника: детерминированная рубрика «желтушности» текста.

Это быстрый базовый слой без LLM: ловит кликбейт-лексику, капс, крики,
вопросы-приманки и маркеры слухов. Семантические переписывания — задача
следующего слоя (LLM-судья), но этот скоринг работает всегда и бесплатно.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

WordPattern = tuple[str, float, re.Pattern[str]]


def _pat(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.UNICODE)


# (код, вес, регулярка)
PANIC_PATTERNS: list[WordPattern] = [
    ("shock", 0.40, _pat(r"\bшок(?:а|е|у|ом|и|ов)?\b|\bшокиру\w*|\bшоков\w*|\bшокирован\w*")),
    ("sensational", 0.40, _pat(r"сенсац\w*")),
    ("urgent", 0.25, _pat(r"\bсрочно\b")),
    ("panic", 0.35, _pat(r"паник\w*")),
    ("catastrophe", 0.25, _pat(r"катастроф\w*")),
    ("apocalypse", 0.40, _pat(r"апокалип\w*")),
    ("horror", 0.30, _pat(r"\bужас\w*")),
    ("nightmare", 0.30, _pat(r"\bкошмар\w*")),
    ("hide", 0.30, _pat(r"\bскрыва\w*")),
    ("touch_everyone", 0.35, _pat(r"всех\s+косн[её]тся")),
    ("you_wont_believe", 0.40, _pat(r"вы\s+не\s+поверите")),
    ("change_life", 0.35, _pat(r"это\s+изменит\s+(?:вс[её]|жизнь)")),
    ("alarm_doctors", 0.35, _pat(r"бьют\s+тревогу|бь[её]т\s+тревогу|бить\s+тревогу")),
    ("warned_public", 0.20, _pat(r"(?:россиян|жителей|москвичей|петербуржцев|водителей)\s+предупред\w*")),
    ("named_date", 0.20, _pat(r"назван\w*\s+(?:дата|день|срок)")),
    ("only_saves", 0.30, _pat(r"спас[уё]т\s+только")),
    ("internet_blown", 0.30, _pat(r"взорвал\w*\s+интернет")),
    ("must_know", 0.30, _pat(r"должен\s+знать\s+каждый")),
    ("zhest", 0.30, _pat(r"\bжесть\b")),
]

RUMOR_PATTERNS: list[WordPattern] = [
    ("rumor", 0.30, _pat(r"\bпо\s+слухам\b|\bслух(?:и|ов|ам|ами|ах)?\b")),
    ("allegedly", 0.25, _pat(r"\bякобы\b")),
    ("unconfirmed", 0.35, _pat(r"неподтвержд\w*")),
    ("source_says", 0.20, _pat(r"источник\s+(?:сообщил|рассказал|утверждает)")),
    ("leaked_online", 0.20, _pat(r"в\s+сети\s+появил\w*")),
    ("according_to_source", 0.20, _pat(r"по\s+данным\s+источник\w*")),
    ("they_say", 0.10, _pat(r"\bговорят\b")),
]

_CAPS_WORD_RE = re.compile(r"\b[А-ЯЁA-Z]{3,}\b")
_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
# Частые аббревиатуры, которые не считаем «криком капсом».
_CAPS_ABBREV = {
    "США", "СССР", "ООН", "НАТО", "МЧС", "ГИБДД", "ВДВ", "ВУЗ", "ЖКХ", "ЕГЭ", "ОГЭ",
    "РЖД", "ТАСС", "РИА", "ВТБ", "СБЕР", "ФСБ", "МВД", "ФАС", "КПРФ", "ЛДПР", "ЕС",
    "ЕАЭС", "ВОЗ", "МОК", "ФИФА", "УЕФА", "МФЦ", "ЗАГС", "СИЗО", "ИТАР", "ЦБ",
}


class PanicFlag(BaseModel):
    code: str
    weight: float
    fragment: str


class PanicAssessment(BaseModel):
    score: float
    level: Literal["calm", "moderate", "yellow"]
    flags: list[PanicFlag]


def _matches(text: str, patterns: list[WordPattern], limit: int | None = None) -> list[PanicFlag]:
    found: list[PanicFlag] = []
    for code, weight, regex in patterns:
        match = regex.search(text)
        if match:
            found.append(PanicFlag(code=code, weight=weight, fragment=match.group(0)))
            if limit is not None and len(found) >= limit:
                break
    return found


def assess_panic(text: str, *, is_headline: bool = True) -> PanicAssessment:
    """Оценить «желтушность» текста по шкале 0..1."""
    text = (text or "").strip()
    flags: list[PanicFlag] = []

    if is_headline:
        words = _WORD_RE.findall(text)
        caps: list[str] = []
        for match in _CAPS_WORD_RE.finditer(text):
            token = match.group(0)
            if token in _CAPS_ABBREV:
                continue
            followed_by_bang = text[match.end() : match.end() + 1] == "!"
            if len(token) >= 4 or followed_by_bang:
                caps.append(token)
        if words and caps:
            flags.append(PanicFlag(code="caps", weight=0.30, fragment=" ".join(caps[:3])))
        exclamations = text.count("!")
        if exclamations:
            flags.append(PanicFlag(code="exclamation", weight=min(0.36, 0.12 * exclamations), fragment="!" * exclamations))
        if text.endswith("?"):
            flags.append(PanicFlag(code="question", weight=0.12, fragment="?"))
        if text.endswith("...") or text.endswith("…"):
            flags.append(PanicFlag(code="ellipsis", weight=0.10, fragment="..."))

    flags.extend(_matches(text, PANIC_PATTERNS, limit=6))
    flags.extend(_matches(text, RUMOR_PATTERNS, limit=4))

    score = round(min(1.0, sum(f.weight for f in flags)), 2)
    if score >= 0.5:
        level: Literal["calm", "moderate", "yellow"] = "yellow"
    elif score >= 0.25:
        level = "moderate"
    else:
        level = "calm"
    return PanicAssessment(score=score, level=level, flags=flags)


def is_yellow(text: str, *, is_headline: bool = True, threshold: float = 0.5) -> bool:
    return assess_panic(text, is_headline=is_headline).score >= threshold
