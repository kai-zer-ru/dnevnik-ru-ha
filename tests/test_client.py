"""Поведение клиента API: коды ответов, маскировка токена."""
from __future__ import annotations

import json

from yarl import URL

import aiohttp
import pytest

from custom_components.dnevnik_ru.coordinator import (
    DnevnikApiError,
    DnevnikAuthError,
    DnevnikClient,
    DnevnikRateLimitError,
)


class FakeResponse:
    def __init__(self, status: int, payload) -> None:
        self.status = status
        self._payload = payload
        self.charset = "utf-8"

    async def json(self, content_type=None):
        return self._payload

    async def read(self) -> bytes:
        if isinstance(self._payload, bytes):
            return self._payload
        return json.dumps(self._payload).encode()

    def raise_for_status(self) -> None:
        if self.status >= 400:
            request_info = type("RI", (), {"real_url": URL("https://api.dnevnik.ru/v2.0/fake")})()
            raise aiohttp.ClientResponseError(request_info, (), status=self.status)


class FakeSession:
    """Подмена aiohttp.ClientSession: статус и ответ на каждый путь."""

    def __init__(self, statuses: dict[str, int] | None = None, payload=None) -> None:
        self.statuses = statuses or {}
        self.payload = payload
        self.requested: list[str] = []
        self.headers: list[dict] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.requested.append(url)
        self.headers.append(headers or {})
        status = self.statuses.get(url, 200)
        holder = {"resp": FakeResponse(status, self.payload)}

        class _Ctx:
            async def __aenter__(self_inner):
                return holder["resp"]

            async def __aexit__(self_inner, *exc):
                return False

        return _Ctx()


BASE = "https://api.dnevnik.ru/v2.0"


class TestStatusCodes:
    async def test_ok_returns_payload(self):
        session = FakeSession(payload=[{"id": 1}])
        client = DnevnikClient(session, "TOKEN")
        data = await client.users_me()
        assert data == [{"id": 1}]

    async def test_401_raises_auth_error(self):
        session = FakeSession(statuses={f"{BASE}/users/me": 401})
        client = DnevnikClient(session, "TOKEN")
        with pytest.raises(DnevnikAuthError):
            await client.users_me()

    async def test_429_raises_rate_limit(self):
        session = FakeSession(statuses={f"{BASE}/users/me": 429})
        client = DnevnikClient(session, "TOKEN")
        with pytest.raises(DnevnikRateLimitError):
            await client.users_me()

    async def test_500_raises_api_error(self):
        session = FakeSession(statuses={f"{BASE}/users/me": 500})
        client = DnevnikClient(session, "TOKEN")
        with pytest.raises(DnevnikApiError):
            await client.users_me()

    async def test_403_raises_api_error_not_auth(self):
        """403 — не аутентификация, обычная ошибка API."""
        session = FakeSession(statuses={f"{BASE}/users/me": 403})
        client = DnevnikClient(session, "TOKEN")
        with pytest.raises(DnevnikApiError) as exc:
            await client.users_me()
        assert not isinstance(exc.value, DnevnikAuthError)


class TestPlainAverage:
    async def test_comma_number_is_not_json(self):
        session = FakeSession(payload="4,67".encode())
        client = DnevnikClient(session, "TOKEN")
        data = await client.subject_avg_mark("100", "88001", "7")
        assert data == "4,67"


class TestTokenHeader:
    async def test_token_in_header(self):
        session = FakeSession()
        client = DnevnikClient(session, "SECRET-TOKEN")
        await client.users_me()
        assert session.headers[0] == {"Access-Token": "SECRET-TOKEN"}


class TestTokenMasking:
    def test_mask_replaces_token(self):
        client = DnevnikClient(None, "SECRET-TOKEN")
        text = "Сетевая ошибка при запросе ... SECRET-TOKEN ..."
        assert "***" in client._mask(text)
        assert "SECRET-TOKEN" not in client._mask(text)

    def test_mask_noop_without_token_in_text(self):
        client = DnevnikClient(None, "SECRET-TOKEN")
        assert client._mask("чистый текст") == "чистый текст"

    def test_mask_empty_token(self):
        client = DnevnikClient(None, "")
        assert client._mask("текст") == "текст"
