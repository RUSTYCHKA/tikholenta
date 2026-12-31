import json

import httpx
import pytest

from tikholenta.providers.llm import (
    AllProvidersFailed,
    LLMChain,
    OpenAICompatProvider,
    extract_json,
    providers_from_env,
)


def test_chain_falls_back_to_next_provider() -> None:
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization", ""))
        if request.url.host == "a.example":
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "```json\n{\"ok\": true, \"n\": 3}\n```"}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    chain = LLMChain(
        [
            OpenAICompatProvider("a", "https://a.example/v1", "key-a", "model-a"),
            OpenAICompatProvider("b", "https://b.example/v1", "key-b", "model-b"),
        ],
        client=client,
    )
    result = chain.complete([{"role": "user", "content": "привет"}], json_mode=True)
    assert result.provider == "b"
    assert extract_json(result.text) == {"ok": True, "n": 3}
    assert seen_auth == ["Bearer key-a", "Bearer key-b"]
    client.close()


def test_chain_raises_when_all_fail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    chain = LLMChain([OpenAICompatProvider("a", "https://a.example/v1", "k", "m")], client=client)
    with pytest.raises(AllProvidersFailed) as exc_info:
        chain.complete([{"role": "user", "content": "x"}])
    assert "503" in str(exc_info.value)
    client.close()


def test_extract_json_from_surrounding_text() -> None:
    assert extract_json('Вот результат: {"a": [1, 2]} — надеюсь, помогло') == {"a": [1, 2]}


def test_providers_from_env_only_for_present_keys() -> None:
    assert providers_from_env({}) == []
    providers = providers_from_env({"GROQ_API_KEY": "k1", "GEMINI_API_KEY": "k2", "GEMINI_MODEL": "gemini-x"})
    assert [p.name for p in providers] == ["groq", "gemini"]
    assert providers[1].model == "gemini-x"
    assert json.dumps(providers[0].model)
