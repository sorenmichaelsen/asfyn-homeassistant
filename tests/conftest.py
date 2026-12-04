"""Shared fixtures: a fake asfyn.dk API on top of aioclient_mock."""

from __future__ import annotations

import base64
import hashlib
from datetime import date, timedelta
from typing import Any

import pytest
from yarl import URL

from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.asfyn.api import API_BASE, DEFAULT_CLIENT_SECRET, TOKEN_URL

CUSTOMER = "12345678"
ESTATE = "1000001"
METER = "301"
INSTALLATION = "200001"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The integration depends on recorder, which must start before hass."""
    yield


class FakeAsFyn:
    """Rotating refresh tokens plus canned consumption data."""

    def __init__(self) -> None:
        self.valid_refresh = {"rt-0"}
        self.counter = 0
        self.token_calls = 0
        self.reject_all = False
        # The integration bundles the client secret; require it by default so
        # the tests fail if it ever stops being sent.
        self.require_secret: str | None = DEFAULT_CLIENT_SECRET
        # authorization code -> PKCE code_challenge it was issued for
        self.codes: dict[str, str] = {}
        # (unit, year, month) -> list of (day, value, estimated)
        self.months: dict[tuple[str, int, int], list[tuple[date, float, bool]]] = {}

    def add_days(self, unit: str, start: date, values: list[float], estimated_from: int | None = None) -> None:
        for i, value in enumerate(values):
            day = start + timedelta(days=i)
            est = estimated_from is not None and i >= estimated_from
            self.months.setdefault((unit, day.year, day.month), []).append((day, value, est))

    async def token(self, method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        self.token_calls += 1
        assert data.get("client_id") == "af-spa"
        if self.require_secret is not None and data.get("client_secret") != self.require_secret:
            return AiohttpClientMockResponse(method, url, status=400, json={"error": "invalid_client"})
        bad = AiohttpClientMockResponse(method, url, status=400, json={"error": "invalid_grant"})
        if self.reject_all:
            return bad
        if data.get("grant_type") == "authorization_code":
            assert data.get("redirect_uri") == "https://www.asfyn.dk/select-customer/"
            challenge = self.codes.pop(data.get("code"), None)  # one-time use
            verifier = data.get("code_verifier", "")
            computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            if challenge is None or computed != challenge:
                return bad
        else:
            assert data.get("grant_type") == "refresh_token"
            rt = data.get("refresh_token")
            if rt not in self.valid_refresh:
                return bad
            self.valid_refresh.discard(rt)  # one-time use
        self.counter += 1
        new = f"rt-{self.counter}"
        self.valid_refresh.add(new)
        return AiohttpClientMockResponse(
            method, url, json={"access_token": f"at-{self.counter}", "expires_in": 3600,
                               "refresh_token": new, "token_type": "Bearer"},
        )

    async def consumption(self, method: str, url: URL, data: Any) -> AiohttpClientMockResponse:
        unit = url.path.split("/")[-2]
        key = (unit, int(url.query["year"]), int(url.query["month"]))
        rows = self.months.get(key, [])
        items = [
            {"label": str(d.day), "value": v, "date": f"{d.isoformat()}T01:00:00",
             "isEstimatedMeasurement": e, "isHighlighted": False, "benchmarkPerformance": None}
            for d, v, e in rows
        ]
        return AiohttpClientMockResponse(method, url, json={"summary": {"unit": "GJ"}, "unit": unit, "items": items})


@pytest.fixture
def fake_api(aioclient_mock: AiohttpClientMocker) -> FakeAsFyn:
    fake = FakeAsFyn()
    aioclient_mock.post(TOKEN_URL, side_effect=fake.token)
    aioclient_mock.get(
        f"{API_BASE}/customers/{CUSTOMER}/estates",
        json=[{"id": int(ESTATE), "address": "Testvej 1, 5000 Odense C", "isPrimary": True}],
    )
    aioclient_mock.get(
        f"{API_BASE}/customers/{CUSTOMER}/estates/{ESTATE}/products",
        json=[
            {"productName": "Varmemåler", "installationId": INSTALLATION, "meterId": METER, "type": "heat"},
            {"productName": "Vandmåler", "installationId": "200002", "meterId": "401", "type": "water"},
            {"productName": "", "installationId": "200002", "meterId": None, "type": "renovation"},
        ],
    )
    for unit in ("gj", "m3"):
        aioclient_mock.get(
            f"{API_BASE}/consumptions/{CUSTOMER}/{ESTATE}/{METER}/{INSTALLATION}/{unit}/month",
            side_effect=fake.consumption,
        )
    return fake
