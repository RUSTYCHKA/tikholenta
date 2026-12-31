"""Фейковый Telegram Bot API для тестов и локальных демо (без токена)."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse


class FakeTelegramServer:
    """Мини-сервер, повторяющий семантику getUpdates (offset, long poll) и sendMessage."""

    def __init__(self, token: str = "TEST"):
        self.token = token
        self.updates: list[dict[str, Any]] = []
        self.confirmed_below = 0
        self.next_update_id = 1
        self.api_calls: list[tuple[str, dict[str, Any]]] = []
        self.sent_messages: list[dict[str, Any]] = []
        self._message_id = 1
        self._cond = threading.Condition()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                parts = parsed.path.strip("/").split("/")
                length = int(self.headers.get("Content-Length", 0) or 0)
                body = self.rfile.read(length) if length else b""
                try:
                    params = json.loads(body.decode("utf-8")) if body else {}
                except (ValueError, UnicodeDecodeError):
                    params = {}
                if len(parts) < 2 or not parts[0].startswith("bot"):
                    status, payload = 404, {"ok": False, "error_code": 404, "description": "Not Found"}
                else:
                    status, payload = server._handle_api(parts[0][3:], parts[1], params)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:  # тишина в тестах
                return

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "FakeTelegramServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)

    def __enter__(self) -> "FakeTelegramServer":
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ----------------------------------------------------------- test helpers
    def push_update(self, update: dict[str, Any]) -> None:
        with self._cond:
            self.updates.append(update)
            self._cond.notify_all()

    def push_message(self, text: str, *, chat_id: int = 1, update_id: int | None = None) -> dict[str, Any]:
        with self._cond:
            uid = update_id if update_id is not None else self.next_update_id
            self.next_update_id = max(self.next_update_id, uid + 1)
            update = {
                "update_id": uid,
                "message": {
                    "message_id": uid,
                    "date": int(time.time()),
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": chat_id, "is_bot": False, "first_name": "Test"},
                    "text": text,
                },
            }
            self.updates.append(update)
            self._cond.notify_all()
            return update

    # --------------------------------------------------------------- fake API
    def _handle_api(self, token: str, method: str, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.api_calls.append((method, dict(params)))
        if token != self.token:
            return 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
        if method == "getMe":
            return 200, {"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "TikholentaTest", "username": "tikholenta_test_bot"}}
        if method == "deleteWebhook":
            return 200, {"ok": True, "result": True}
        if method == "sendMessage":
            self.sent_messages.append(dict(params))
            message = {"message_id": self._message_id, "chat": {"id": params.get("chat_id")}, "text": params.get("text", "")}
            self._message_id += 1
            return 200, {"ok": True, "result": message}
        if method == "getUpdates":
            return 200, {"ok": True, "result": self._get_updates(params)}
        return 404, {"ok": False, "error_code": 404, "description": "Not Found"}

    def _get_updates(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        offset = params.get("offset")
        limit = int(params.get("limit", 100))
        timeout = float(params.get("timeout", 0) or 0)
        with self._cond:
            if offset is not None:
                # offset = следующий ожидаемый update_id: всё меньше него подтверждено
                self.confirmed_below = max(self.confirmed_below, int(offset))
            deadline = time.monotonic() + timeout
            while True:
                available = sorted(
                    (u for u in self.updates if int(u["update_id"]) >= self.confirmed_below),
                    key=lambda u: int(u["update_id"]),
                )
                if available or timeout <= 0:
                    return available[:limit]
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._cond.wait(remaining)
