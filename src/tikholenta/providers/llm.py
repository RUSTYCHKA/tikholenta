"""LLM-провайдеры через OpenAI-совместимый API + цепочка фолбэков.

Бесплатные тарифы (Groq, OpenRouter free-модели, Gemini OpenAI-compat)
подключаются через переменные окружения; ключи нигде не логируются.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

import httpx


class LLMProviderError(RuntimeError):
    pass


class AllProvidersFailed(RuntimeError):
    def __init__(self, errors: list[tuple[str, str]]):
        self.errors = errors
        super().__init__("Все LLM-провайдеры недоступны: " + "; ".join(f"{n}: {e}" for n, e in errors))


@dataclass
class LLMResult:
    provider: str
    text: str


@dataclass
class OpenAICompatProvider:
    name: str
    base_url: str
    api_key: str
    model: str

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        client: httpx.Client,
        temperature: float = 0.0,
        max_tokens: int = 800,
        json_mode: bool = False,
        timeout: float = 90.0,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            response = client.post(
                self.base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            raise LLMProviderError(f"timeout: {exc}") from exc
        if response.status_code != 200:
            raise LLMProviderError(f"HTTP {response.status_code}: {response.text[:200]}")
        try:
            data = response.json()
            return data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError(f"неожиданный ответ: {response.text[:200]}") from exc


class LLMChain:
    """Пробует провайдеров по очереди, пока кто-нибудь не ответит."""

    def __init__(self, providers: list[OpenAICompatProvider], *, client: httpx.Client | None = None):
        if not providers:
            raise ValueError("нужен хотя бы один провайдер")
        self.providers = providers
        self._own_client = client is None
        self._client = client or httpx.Client()

    def close(self) -> None:
        if self._own_client:
            self._client.close()

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 800,
        json_mode: bool = False,
        timeout: float = 90.0,
    ) -> LLMResult:
        errors: list[tuple[str, str]] = []
        for provider in self.providers:
            try:
                text = provider.complete(
                    messages,
                    client=self._client,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=json_mode,
                    timeout=timeout,
                )
                return LLMResult(provider=provider.name, text=text)
            except LLMProviderError as exc:
                errors.append((provider.name, str(exc)))
        raise AllProvidersFailed(errors)


def providers_from_env(env: dict[str, str] | None = None) -> list[OpenAICompatProvider]:
    """Собрать провайдеров из ключей окружения (только те, что заданы)."""
    env = env if env is not None else dict(os.environ)
    providers: list[OpenAICompatProvider] = []
    if env.get("GROQ_API_KEY"):
        providers.append(
            OpenAICompatProvider(
                name="groq",
                base_url=env.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
                api_key=env["GROQ_API_KEY"],
                model=env.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
            )
        )
    if env.get("OPENROUTER_API_KEY"):
        providers.append(
            OpenAICompatProvider(
                name="openrouter",
                base_url=env.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                api_key=env["OPENROUTER_API_KEY"],
                model=env.get("OPENROUTER_MODEL", "openrouter/free"),
            )
        )
    if env.get("GEMINI_API_KEY"):
        providers.append(
            OpenAICompatProvider(
                name="gemini",
                base_url=env.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai"),
                api_key=env["GEMINI_API_KEY"],
                model=env.get("GEMINI_MODEL", "gemini-2.5-flash"),
            )
        )
    return providers


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def extract_json(text: str) -> Any:
    """Достать JSON из ответа LLM (в т.ч. из ```-блока или с текстом вокруг)."""
    cleaned = _FENCE_RE.sub("", text.strip()).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0]
    if not starts:
        raise ValueError("в ответе нет JSON")
    start = min(starts)
    end = max(cleaned.rfind("}"), cleaned.rfind("]"))
    if end <= start:
        raise ValueError("не удалось выделить JSON")
    return json.loads(cleaned[start : end + 1])
