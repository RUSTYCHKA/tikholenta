"""Минимальный клиент Telegram Bot API (long polling, sendMessage)."""
from __future__ import annotations

from typing import Any

import httpx


class TelegramError(RuntimeError):
    def __init__(self, code: int, description: str, method: str = ""):
        self.code = code
        self.description = description
        self.method = method
        super().__init__(f"Telegram API error {code} in {method or 'call'}: {description}")


class TelegramClient:
    """Синхронный клиент Bot API; base_url можно подменить для тестов."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout: float = 35.0,
        client: httpx.Client | None = None,
    ):
        self.token = token
        self.base_url = base_url.rstrip("/")
        self._own_client = client is None
        self._client = client or httpx.Client(timeout=timeout)
        self.timeout = timeout

    def close(self) -> None:
        if self._own_client:
            self._client.close()

    def __enter__(self) -> "TelegramClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _call(self, method: str, params: dict[str, Any] | None = None, *, read_timeout: float | None = None) -> Any:
        url = f"{self.base_url}/bot{self.token}/{method}"
        timeout = read_timeout if read_timeout is not None else self.timeout
        try:
            response = self._client.post(url, json=params or {}, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise TelegramError(0, f"timeout: {exc}", method) from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramError(response.status_code, response.text[:200], method) from exc
        if not data.get("ok"):
            raise TelegramError(int(data.get("error_code", response.status_code)), data.get("description", "unknown"), method)
        return data.get("result")

    def get_me(self) -> dict[str, Any]:
        return self._call("getMe")

    def delete_webhook(self, *, drop_pending_updates: bool = False) -> bool:
        return bool(self._call("deleteWebhook", {"drop_pending_updates": drop_pending_updates}))

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout: int = 0,
        limit: int = 100,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"timeout": timeout, "limit": limit}
        if offset is not None:
            params["offset"] = offset
        if allowed_updates:
            params["allowed_updates"] = allowed_updates
        # читаем дольше, чем висит long poll
        read_timeout = max(self.timeout, timeout + 15.0)
        result = self._call("getUpdates", params, read_timeout=read_timeout)
        return list(result or [])

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        disable_web_page_preview: bool = True,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self._call("sendMessage", params)
