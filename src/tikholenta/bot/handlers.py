"""Минимальные обработчики апдейтов (демо-режим без LLM)."""
from __future__ import annotations

from typing import Any, Callable

from ..providers.telegram import TelegramClient

WELCOME_TEXT = (
    "Тихолента на связи. Я собираю спокойные новости из проверенных источников "
    "и не разгоняю панику. Настройка ленты и разбор пересланных новостей — на следующем этапе."
)
HELP_TEXT = "Команды: /start — приветствие, /help — эта справка."
STUB_REPLY = "Принял. Разбор пересланной новости появится, когда подключим LLM и внешний поиск."


def make_demo_handler(telegram: TelegramClient) -> Callable[[dict[str, Any]], None]:
    def handle_update(update: dict[str, Any]) -> None:
        message = update.get("message") or update.get("edited_message") or {}
        if not isinstance(message, dict):
            return
        chat = message.get("chat") or {}
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        if chat_id is None:
            return
        text = (message.get("text") or message.get("caption") or "").strip()
        if text.startswith("/start"):
            reply = WELCOME_TEXT
        elif text.startswith("/help"):
            reply = HELP_TEXT
        else:
            reply = STUB_REPLY
        telegram.send_message(int(chat_id), reply)

    return handle_update
