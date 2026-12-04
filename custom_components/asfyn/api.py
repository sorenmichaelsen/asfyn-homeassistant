"""Client for the asfyn.dk self-service API.

This module depends only on aiohttp, so it can be used outside Home Assistant
(see tools/try_api.py).
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp

AUTHORIZE_URL = "https://accounts.forsyningslogin.dk/connect/authorize"
TOKEN_URL = "https://accounts.forsyningslogin.dk/connect/token"
# Where the portal's own login sends the browser back to. The login server
# only accepts return addresses registered for the app, so Home Assistant
# can't receive the redirect itself: the user copies this address back.
REDIRECT_URI = "https://www.asfyn.dk/select-customer/"
SCOPE = "openid profile customer offline_access"
# The asfyn.dk website authenticates the "af-spa" app with this secret on every
# token request; without it the login server answers invalid_client. It is not
# really secret: it is published in the asfyn.dk web app that every visitor's
# browser downloads. Bundling it lets setup work without the user finding it.
DEFAULT_CLIENT_SECRET = "208c7724d296407aa22f31fa200c6459"
API_BASE = "https://efselfserviceapi.azurewebsites.net/api"
CLIENT_ID = "af-spa"
ORIGIN = "https://www.asfyn.dk"

UNIT_ENERGY = "gj"
UNIT_VOLUME = "m3"

_TIMEOUT = aiohttp.ClientTimeout(total=30)
# Renew the access token this many seconds before it expires.
_EXPIRY_MARGIN = 120


class AsFynError(Exception):
    """Base error."""


class AsFynAuthError(AsFynError):
    """The refresh token was rejected: a new login is needed."""


class AsFynClientRejected(AsFynAuthError):
    """The login server rejected the app itself (error invalid_client)."""


class AsFynLoginError(AsFynError):
    """The address pasted after logging in could not be used."""


class AsFynWebsiteLogin(AsFynLoginError):
    """The pasted address came from the asfyn.dk website's own login.

    After our login, the asfyn.dk page doesn't recognise the result, starts its
    own login, and the browser ends on a second address. We need the first.
    """


# Marks our state values so they can be told apart from the website's own
# (which are 32 lowercase hex characters).
STATE_PREFIX = "ha-"


class AsFynApiError(AsFynError):
    """The API failed or returned something unexpected."""


@dataclass(frozen=True, slots=True)
class LoginRequest:
    """One MitID login attempt, protected with PKCE."""

    url: str
    state: str
    code_verifier: str


def new_login_request() -> LoginRequest:
    """Build a login link. Only the holder of code_verifier can use the result."""
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    state = STATE_PREFIX + secrets.token_urlsafe(24)
    query = urlencode(
        {
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "response_mode": "query",
        }
    )
    return LoginRequest(f"{AUTHORIZE_URL}?{query}", state, verifier)


def parse_login_result(pasted: str, expected_state: str) -> str:
    """Get the authorization code out of the address the browser landed on."""
    text = pasted.strip()
    query = urlsplit(text).query if "://" in text else text.lstrip("?")
    params = {k: v[0] for k, v in parse_qs(query).items()}
    if "error" in params:
        raise AsFynLoginError(params.get("error_description") or params["error"])
    code = params.get("code")
    if not code:
        raise AsFynLoginError("no code in the address")
    state = params.get("state", "")
    if state != expected_state:
        if not state.startswith(STATE_PREFIX):
            raise AsFynWebsiteLogin("the address is from the asfyn.dk website's own login")
        raise AsFynLoginError("the address is from a different login attempt")
    return code


@dataclass(frozen=True, slots=True)
class Reading:
    """One day's consumption."""

    day: date
    value: float
    estimated: bool


@dataclass(frozen=True, slots=True)
class Estate:
    """An address the customer has products at."""

    id: str
    address: str
    primary: bool


@dataclass(frozen=True, slots=True)
class Product:
    """A meter at an estate."""

    type: str  # "heat", "water", ...
    name: str
    meter: str
    installation: str


class AsFynClient:
    """Keeps an access token alive and fetches consumption data."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        refresh_token: str = "",
        on_refresh_token: Callable[[str], Awaitable[None] | None] | None = None,
        client_secret: str = "",
    ) -> None:
        self._session = session
        self._refresh_token = _clean_token(refresh_token)
        self._client_secret = client_secret.strip() or DEFAULT_CLIENT_SECRET
        self._on_refresh_token = on_refresh_token
        self._access_token: str | None = None
        self._expires_at = 0.0

    @property
    def refresh_token(self) -> str:
        """The current refresh token (it changes on every renewal)."""
        return self._refresh_token

    async def login_with_code(self, code: str, code_verifier: str) -> None:
        """Finish a MitID login: trade the authorization code for tokens."""
        await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": code_verifier,
            },
            "Login code rejected",
        )
        if not self._refresh_token:
            raise AsFynApiError("The login gave no refresh token")

    async def refresh(self) -> None:
        """Trade the refresh token for a new access token."""
        if not self._refresh_token:
            raise AsFynAuthError("No refresh token")
        await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": self._refresh_token},
            "Refresh token rejected",
        )

    async def _token_request(self, data: dict[str, str], rejected: str) -> None:
        data = {**data, "client_id": CLIENT_ID}
        if self._client_secret:
            data["client_secret"] = self._client_secret
        try:
            async with self._session.post(
                TOKEN_URL,
                data=data,
                headers={"Accept": "application/json", "Origin": ORIGIN},
                timeout=_TIMEOUT,
            ) as resp:
                body = await _json(resp)
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AsFynApiError(f"Token request failed: {err}") from err

        if status in (400, 401):
            error = body.get("error", status)
            if error in ("invalid_client", "unauthorized_client"):
                raise AsFynClientRejected(f"Login server rejected the app: {error}")
            raise AsFynAuthError(f"{rejected}: {error}")
        if status != 200 or "access_token" not in body:
            raise AsFynApiError(f"Token request returned HTTP {status}")

        new_refresh = body.get("refresh_token")
        if new_refresh and new_refresh != self._refresh_token:
            # Duende IdentityServer rotates refresh tokens: the old one is now
            # spent, so hand the new one to the caller to store right away.
            self._refresh_token = new_refresh
            if self._on_refresh_token is not None:
                result = self._on_refresh_token(new_refresh)
                if result is not None:
                    await result

        self._access_token = body["access_token"]
        self._expires_at = time.monotonic() + int(body.get("expires_in", 3600))

    async def _ensure_token(self) -> str:
        if (
            self._access_token is None
            or time.monotonic() > self._expires_at - _EXPIRY_MARGIN
        ):
            await self.refresh()
        assert self._access_token is not None
        return self._access_token

    async def get_estates(self, customer_id: str) -> list[Estate]:
        """Addresses belonging to the customer."""
        body = await self._get(f"{API_BASE}/customers/{customer_id}/estates", {})
        if not isinstance(body, list):
            raise AsFynApiError("Unexpected estates response")
        return [
            Estate(
                id=str(item["id"]),
                address=item.get("address") or item.get("name") or str(item["id"]),
                primary=bool(item.get("isPrimary")),
            )
            for item in body
            if item.get("id") is not None
        ]

    async def get_products(self, customer_id: str, estate: str) -> list[Product]:
        """Meters at an estate. Products without a meter are left out."""
        body = await self._get(
            f"{API_BASE}/customers/{customer_id}/estates/{estate}/products",
            {"isLarge": "false"},
        )
        if not isinstance(body, list):
            raise AsFynApiError("Unexpected products response")
        return [
            Product(
                type=str(item.get("type") or ""),
                name=item.get("productName") or "",
                meter=str(item["meterId"]),
                installation=str(item["installationId"]),
            )
            for item in body
            if item.get("meterId") and item.get("installationId")
        ]

    async def _get(self, url: str, params: dict[str, Any]) -> Any:
        for attempt in range(2):
            token = await self._ensure_token()
            try:
                async with self._session.get(
                    url,
                    params=params,
                    headers={
                        "Accept": "application/json",
                        "Authorization": f"Bearer {token}",
                        "Origin": ORIGIN,
                    },
                    timeout=_TIMEOUT,
                ) as resp:
                    if resp.status == 401 and attempt == 0:
                        # Token revoked or expired early: renew once and retry.
                        self._access_token = None
                        continue
                    if resp.status != 200:
                        raise AsFynApiError(f"GET {url} returned HTTP {resp.status}")
                    try:
                        return await resp.json(content_type=None)
                    except ValueError as err:
                        raise AsFynApiError(f"GET {url} returned invalid JSON") from err
            except (aiohttp.ClientError, TimeoutError) as err:
                raise AsFynApiError(f"GET {url} failed: {err}") from err
        raise AsFynApiError(f"GET {url} kept returning 401")

    async def get_month(
        self,
        customer_id: str,
        estate: str,
        product: Product,
        unit: str,
        year: int,
        month: int,
    ) -> list[Reading]:
        """Daily readings for one month, in GJ (unit 'gj') or m³ (unit 'm3')."""
        first = date(year, month, 1)
        params = {
            "year": year,
            "quarter": (month - 1) // 3 + 1,
            "week": first.isocalendar()[1],
            "month": month,
            "day": 1,
        }
        body = await self._get(
            f"{API_BASE}/consumptions/{customer_id}/{estate}/"
            f"{product.meter}/{product.installation}/{unit}/month",
            params,
        )
        if not isinstance(body, dict):
            raise AsFynApiError("Unexpected consumption response")
        readings: list[Reading] = []
        for item in body.get("items") or []:
            value = item.get("value")
            raw_date = item.get("date")
            if value is None or not raw_date:
                continue
            readings.append(
                Reading(
                    day=date.fromisoformat(raw_date[:10]),
                    value=float(value),
                    estimated=bool(item.get("isEstimatedMeasurement")),
                )
            )
        readings.sort(key=lambda r: r.day)
        return readings


def _clean_token(token: str) -> str:
    token = token.strip().strip('"').strip()
    return token.removeprefix("Bearer ").strip()


def split_pasted_login(pasted: str) -> tuple[str, str]:
    """Split what the user pastes into (customer_id, refresh_token).

    The copy-token bookmark copies "<customer>|<token>". Users may instead
    paste just the token, or paste the two parts in any order. Returns an empty
    customer_id when only a token was pasted.
    """
    parts = [p.strip() for p in pasted.replace("\n", "|").split("|") if p.strip()]
    is_num = lambda p: re.fullmatch(r"\d{4,}", p) is not None
    customer = ""
    token = ""
    if len(parts) == 1:
        token = parts[0]
    elif len(parts) == 2:
        a, b = parts
        # The bookmark copies "<customer>|<token>". The customer is all digits;
        # the token is the other part (or, if both look numeric, the longer one).
        if is_num(a) and not is_num(b):
            customer, token = a, b
        elif is_num(b) and not is_num(a):
            customer, token = b, a
        else:
            customer, token = sorted(parts, key=len)[0], sorted(parts, key=len)[1]
    else:
        for part in parts:
            if is_num(part) and not customer:
                customer = part
            elif len(part) >= 20:
                token = part
    return customer, _clean_token(token)


async def _json(resp: aiohttp.ClientResponse) -> dict[str, Any]:
    try:
        body = await resp.json(content_type=None)
    except (ValueError, aiohttp.ContentTypeError):
        return {}
    return body if isinstance(body, dict) else {}
