"""Async API client for Nexprint."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import html
import os
import re
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse
import uuid

import aiohttp
from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import (
    BASE_URL,
    CLIENT_ID,
    DEFAULT_PAGE_SIZE,
    ENDPOINT_AUTH_AUTHORIZE,
    ENDPOINT_AUTH_KEY,
    ENDPOINT_AUTH_LOGIN,
    ENDPOINT_AUTH_TOKEN,
    ENDPOINT_CHESTS,
    ENDPOINT_MESSAGE_STATE,
    ENDPOINT_POINTS_BASIC,
    ENDPOINT_POINTS_TRANSACTIONS,
    ENDPOINT_SEARCH,
    ENDPOINT_SELF_LIST,
    ENDPOINT_USER_DASHBOARD,
    ENDPOINT_VOUCHERS,
    ENDPOINT_WALLET_INFO,
)


class NexprintApiError(Exception):
    """Base exception for Nexprint API errors."""


class NexprintAuthError(NexprintApiError):
    """Raised when login fails or a session token is invalid/expired."""


@dataclass(slots=True)
class NexprintModelSummary:
    """Normalized summary of a Nexprint 3D model."""

    model_id: str
    public_id: str
    title: str
    author: str | None
    url: str | None
    downloads: int
    likes: int


@dataclass(slots=True)
class NexprintSearchResult:
    """Normalized search result payload."""

    keyword: str
    total: int
    models: list[NexprintModelSummary]


@dataclass(slots=True)
class NexprintAccountData:
    """Combined profile, statistics, points, and message state for Nexprint."""

    user_id: str
    nickname: str
    email: str | None
    country_name: str | None
    avatar_url: str | None
    printers: list[str]
    following: int
    followers: int
    published_models: int
    total_likes: int
    total_favorites: int
    total_downloads: int
    total_prints: int
    points_balance: int
    available_points: int
    frozen_points: int
    frozen_unlocks_at: int | None
    next_unlock_at: int | None
    unlock_schedule: dict[str, int]
    expiring_points: int
    chests_available: int
    wallet_available: float
    wallet_total_earned: float
    wallet_withdrawn: float
    wallet_pending_withdrawal: float
    wallet_withdraw_count: int
    vouchers_available: int
    vouchers_used: int
    available_vouchers: list[dict[str, Any]]
    best_voucher: dict[str, Any] | None
    models_in_review: int
    models_failed: int
    review_models: list[dict[str, Any]]
    failed_models: list[dict[str, Any]]
    unread_messages_total: int
    unread_system: int
    unread_comments: int
    unread_following: int
    unread_activity: int
    unread_models: int
    raw_user_data: dict[str, Any]


def _encrypt_password(password: str, public_key_b64: str) -> dict[str, str]:
    """Encrypt password using Elegoo's hybrid AES-128-CBC + RSA-PKCS1v15 scheme."""
    der_bytes = base64.b64decode(public_key_b64)
    public_key = serialization.load_der_public_key(der_bytes)

    aes_key = os.urandom(16)
    aes_iv = os.urandom(16)

    padder = padding.PKCS7(128).padder()
    padded_pw = padder.update(password.encode("utf-8")) + padder.finalize()

    cipher = Cipher(algorithms.AES(aes_key), modes.CBC(aes_iv))
    encryptor = cipher.encryptor()
    encrypted_pw = encryptor.update(padded_pw) + encryptor.finalize()

    enc_key = public_key.encrypt(aes_key, asym_padding.PKCS1v15())
    enc_iv = public_key.encrypt(aes_iv, asym_padding.PKCS1v15())

    return {
        "password": base64.b64encode(encrypted_pw).decode("ascii"),
        "aesKey": base64.b64encode(enc_key).decode("ascii"),
        "aesIv": base64.b64encode(enc_iv).decode("ascii"),
    }


def _generate_pkce() -> tuple[str, str]:
    """Generate a PKCE (code_verifier, code_challenge) pair."""
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(value: str | None) -> str | None:
    """Return plain text from an HTML fragment."""
    if not value:
        return None
    text = html.unescape(_TAG_RE.sub(" ", value))
    return " ".join(text.split()) or None


def _parse_self_models(payload: Any) -> list[dict[str, Any]]:
    """Extract models from a selfList payload."""
    if not isinstance(payload, list):
        return []
    models: list[dict[str, Any]] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        model = entry.get("modelBaseInfoRespVO")
        if not isinstance(model, dict):
            continue
        public_id = str(model.get("modelOutId") or "")
        internal_id = str(model.get("id") or "")
        models.append(
            {
                "model_id": internal_id or public_id,
                "public_id": public_id or None,
                "name": str(model.get("modelName") or "Unknown Model"),
                "reason": _strip_html(model.get("examineMsg")),
                "url": f"{BASE_URL}/en/models/{public_id}" if public_id else None,
                "edit_url": (
                    f"{BASE_URL}/en/editUpload/{internal_id}"
                    if internal_id
                    else None
                ),
            }
        )
    return models


def _count_chests(payload: Any) -> int:
    """Count available chests in a bonus-pool payload."""
    if not isinstance(payload, dict):
        return 0
    items = payload.get("items")
    return len(items) if isinstance(items, list) else 0


def _parse_vouchers(payload: Any) -> list[dict[str, Any]]:
    """Extract vouchers from an expansion-coupons payload."""
    if not isinstance(payload, dict):
        return []
    items = payload.get("items")
    if not isinstance(items, list):
        return []
    vouchers: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        factor = item.get("factor")
        vouchers.append(
            {
                "voucher_id": str(item.get("voucherId") or ""),
                "name": str(item.get("name") or "Voucher"),
                "status": item.get("status"),
                "factor": float(factor)
                if isinstance(factor, (int, float))
                else None,
                "cap_value": item.get("capValue"),
                "expires_at": item.get("expiresAt"),
            }
        )
    return vouchers


def _parse_points_unlocks(payload: Any) -> list[tuple[int, int]]:
    """Extract (unlock time, points) pairs from a points transactions payload."""
    if not isinstance(payload, dict):
        return []
    items = payload.get("list")
    if not isinstance(items, list):
        return []
    events: list[tuple[int, int]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        unlock_at = item.get("frozenUnlockAt")
        points = item.get("points")
        if isinstance(unlock_at, int) and isinstance(points, int):
            events.append((unlock_at, points))
    return events


def _daily_unlock_schedule(
    events: list[tuple[int, int]], now_ms: int
) -> tuple[int | None, dict[str, int]]:
    """Bucket future points unlocks by UTC date: today plus the next 7 days."""
    today = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).date()
    schedule: dict[str, int] = {
        (today + timedelta(days=offset)).isoformat(): 0 for offset in range(8)
    }
    future = [(ts, points) for ts, points in events if ts > now_ms]
    if not future:
        return None, schedule
    for unlock_at, points in future:
        day = datetime.fromtimestamp(unlock_at / 1000, tz=timezone.utc).date()
        key = day.isoformat()
        schedule[key] = schedule.get(key, 0) + points
    return min(ts for ts, _ in future), schedule


class NexprintApiClient:
    """Async client for Nexprint's web gateway API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str | None = None,
        password: str | None = None,
        access_token: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        self._session = session
        self._email = email.strip() if email else None
        self._password = password
        self._access_token = access_token.strip() if access_token else None
        self._refresh_token = refresh_token.strip() if refresh_token else None

    @property
    def access_token(self) -> str | None:
        """Return the current access token."""
        return self._access_token

    @property
    def refresh_token(self) -> str | None:
        """Return the current refresh token."""
        return self._refresh_token

    def _headers(self, *, json_body: bool = True) -> dict[str, str]:
        headers = {
            "Accept": "application/json, */*",
            "client-id": CLIENT_ID,
            "user-lang": "en",
            "x-client-request-id": str(uuid.uuid4()),
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}/",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"
            ),
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
        return headers

    def _unwrap(self, payload: Any) -> Any:
        """Validate Nexprint's wrapped JSON status code inside HTTP 200 responses."""
        if not isinstance(payload, dict):
            raise NexprintApiError("Unexpected non-object JSON response from Nexprint")

        code = payload.get("code")
        if code is not None and str(code) not in ("0", "200"):
            msg = str(payload.get("msg") or payload.get("message") or code)
            if (
                str(code) in ("401", "403")
                or "登录" in msg
                or "token" in msg.lower()
                or "auth" in msg.lower()
            ):
                raise NexprintAuthError(f"Nexprint auth error ({code}): {msg}")
            raise NexprintApiError(f"Nexprint gateway error ({code}): {msg}")

        data = payload.get("data")
        return data if data is not None else payload

    async def async_login_with_password(self) -> tuple[str, str | None]:
        """Perform Elegoo's RSA+AES login flow and obtain Nexprint tokens."""
        if not self._email or not self._password:
            raise NexprintAuthError("Email and password are required")

        try:
            async with asyncio.timeout(20):
                # 1. Fetch RSA public key
                async with self._session.post(
                    f"{BASE_URL}{ENDPOINT_AUTH_KEY}",
                    json={"clientId": CLIENT_ID},
                    headers=self._headers(),
                ) as resp:
                    if resp.status >= 400:
                        raise NexprintApiError(f"Auth key HTTP {resp.status}")
                    key_data = self._unwrap(await resp.json(content_type=None))

                public_key = key_data.get("publicKey")
                if not public_key:
                    raise NexprintApiError("Missing publicKey in auth key response")

                # 2. Encrypt password and log in
                encrypted = _encrypt_password(self._password, public_key)
                login_body = {
                    "clientId": CLIENT_ID,
                    "email": self._email,
                    **encrypted,
                }
                async with self._session.post(
                    f"{BASE_URL}{ENDPOINT_AUTH_LOGIN}",
                    json=login_body,
                    headers=self._headers(),
                ) as resp:
                    if resp.status in (401, 403):
                        raise NexprintAuthError("Invalid Nexprint email or password")
                    if resp.status >= 400:
                        raise NexprintApiError(f"Login HTTP {resp.status}")
                    login_data = self._unwrap(await resp.json(content_type=None))

                sso_token = login_data.get("token")
                sso_refresh = login_data.get("refreshToken")
                if not sso_token:
                    raise NexprintAuthError("Login succeeded but returned no token")

                self._access_token = str(sso_token)
                self._refresh_token = str(sso_refresh) if sso_refresh else None

                # 3. Exchange OIDC authorization code for Nexprint gateway session
                verifier, challenge = _generate_pkce()
                redirect_uri = f"{BASE_URL}/en/auth/callback"
                async with self._session.post(
                    f"{BASE_URL}{ENDPOINT_AUTH_AUTHORIZE}",
                    params={
                        "clientId": CLIENT_ID,
                        "responseType": "code",
                        "redirectUri": redirect_uri,
                        "codeChallenge": challenge,
                        "codeChallengeMethod": "S256",
                    },
                    headers=self._headers(json_body=False),
                ) as auth_resp:
                    if auth_resp.status == 200:
                        auth_json = await auth_resp.json(content_type=None)
                        redir = auth_json.get("redirectUri") or (
                            auth_json.get("data") or {}
                        ).get("redirectUri")
                        if redir:
                            code_vals = parse_qs(urlparse(redir).query).get("code")
                            if code_vals:
                                async with self._session.post(
                                    f"{BASE_URL}{ENDPOINT_AUTH_TOKEN}",
                                    data={
                                        "grantType": "authorization_code",
                                        "code": code_vals[0],
                                        "redirectUri": redirect_uri,
                                        "codeVerifier": verifier,
                                        "clientId": CLIENT_ID,
                                    },
                                    headers={
                                        **self._headers(json_body=False),
                                        "Content-Type": "application/x-www-form-urlencoded",
                                    },
                                ) as tok_resp:
                                    if tok_resp.status == 200:
                                        tok_json = await tok_resp.json(
                                            content_type=None
                                        )
                                        if tok_json.get("access_token"):
                                            self._access_token = tok_json[
                                                "access_token"
                                            ]
                                        if tok_json.get("refresh_token"):
                                            self._refresh_token = tok_json[
                                                "refresh_token"
                                            ]

                return self._access_token, self._refresh_token

        except TimeoutError as err:
            raise NexprintApiError("Timed out authenticating with Nexprint") from err
        except (aiohttp.ClientError, ValueError) as err:
            raise NexprintApiError(f"Network/JSON error during login: {err}") from err

    async def async_refresh_access_token(self) -> bool:
        """Attempt to refresh access_token using refresh_token."""
        if not self._refresh_token:
            return False

        try:
            async with asyncio.timeout(15):
                async with self._session.post(
                    f"{BASE_URL}{ENDPOINT_AUTH_TOKEN}",
                    data={
                        "grantType": "refresh_token",
                        "refreshToken": self._refresh_token,
                        "clientId": CLIENT_ID,
                    },
                    headers={
                        **self._headers(json_body=False),
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                ) as resp:
                    if resp.status != 200:
                        return False
                    payload = await resp.json(content_type=None)
                    new_access = payload.get("access_token") or (
                        payload.get("data") or {}
                    ).get("access_token")
                    new_refresh = payload.get("refresh_token") or (
                        payload.get("data") or {}
                    ).get("refresh_token")
                    if new_access:
                        self._access_token = str(new_access)
                        if new_refresh:
                            self._refresh_token = str(new_refresh)
                        return True
        except (TimeoutError, aiohttp.ClientError, ValueError):
            return False
        return False

    async def _async_request(
        self, method: str, endpoint: str, *, require_auth: bool = True, **kwargs: Any
    ) -> Any:
        """Make a gateway call with automatic token refresh / re-login."""
        if require_auth and not self._access_token and self._email and self._password:
            await self.async_login_with_password()

        for attempt in range(2):
            try:
                async with asyncio.timeout(15):
                    async with self._session.request(
                        method,
                        f"{BASE_URL}{endpoint}",
                        headers=self._headers(json_body="json" in kwargs),
                        **kwargs,
                    ) as resp:
                        if resp.status in (401, 403):
                            raise NexprintAuthError(f"HTTP {resp.status}")
                        if resp.status >= 400:
                            raise NexprintApiError(f"HTTP {resp.status} on {endpoint}")
                        raw = await resp.json(content_type=None)
                return self._unwrap(raw)
            except NexprintAuthError:
                if attempt == 0 and require_auth:
                    if await self.async_refresh_access_token():
                        continue
                    if self._email and self._password:
                        await self.async_login_with_password()
                        continue
                raise
            except TimeoutError as err:
                raise NexprintApiError(f"Timed out calling {endpoint}") from err
            except (aiohttp.ClientError, ValueError) as err:
                raise NexprintApiError(f"Network/JSON error on {endpoint}: {err}") from err

        raise NexprintAuthError("Unable to authenticate with Nexprint")

    async def async_get_account_data(self) -> NexprintAccountData:
        """Fetch dashboard stats, points, wallet, vouchers, review, and unread counts."""
        dashboard_root = await self._async_request("POST", ENDPOINT_USER_DASHBOARD)
        msg_data, points_data = await asyncio.gather(
            self._async_request("GET", ENDPOINT_MESSAGE_STATE),
            self._async_request("GET", ENDPOINT_POINTS_BASIC),
        )

        (
            chests_data,
            review_data,
            failed_data,
            wallet_data,
            voucher_data,
        ) = await asyncio.gather(
            self._async_request(
                "GET", ENDPOINT_CHESTS, params={"statuses": "AVAILABLE"}
            ),
            self._async_request(
                "GET",
                ENDPOINT_SELF_LIST.format(bucket=0),
                params={"loadGeneratorInfo": "true"},
            ),
            self._async_request(
                "GET",
                ENDPOINT_SELF_LIST.format(bucket=1),
                params={"loadGeneratorInfo": "true"},
            ),
            self._async_request("GET", ENDPOINT_WALLET_INFO),
            self._async_request("GET", ENDPOINT_VOUCHERS),
        )

        user_data = dashboard_root.get("userData") or {}
        stats = dashboard_root.get("userStatistics") or {}
        printers_raw = dashboard_root.get("printerRespVOs") or []
        printers = [
            p.get("printerTypeName")
            for p in printers_raw
            if isinstance(p, dict) and p.get("printerTypeName")
        ]
        points = points_data if isinstance(points_data, dict) else {}

        review_models = _parse_self_models(review_data)
        failed_models = _parse_self_models(failed_data)

        wallet = wallet_data if isinstance(wallet_data, dict) else {}
        vouchers = _parse_vouchers(voucher_data)
        available_vouchers = [
            voucher for voucher in vouchers if voucher["status"] == "AVAILABLE"
        ]
        best_voucher = max(
            (
                voucher
                for voucher in available_vouchers
                if voucher["factor"] is not None
            ),
            key=lambda voucher: voucher["factor"],
            default=None,
        )

        frozen_unlocks_at = points.get("frozenUnlockAt")
        if not isinstance(frozen_unlocks_at, int):
            frozen_unlocks_at = None

        frozen_points = int(
            points.get("frozenPoints") or stats.get("frozenPoints") or 0
        )
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        unlock_events: list[tuple[int, int]] = []
        if frozen_points > 0:
            fetched = 0
            total: int | None = None
            for page in range(1, 21):
                tx_data = await self._async_request(
                    "GET",
                    ENDPOINT_POINTS_TRANSACTIONS,
                    params={"pageNo": str(page), "pageSize": "50"},
                )
                if not isinstance(tx_data, dict):
                    break
                items = tx_data.get("list")
                if not isinstance(items, list) or not items:
                    break
                page_events = _parse_points_unlocks(tx_data)
                unlock_events.extend(
                    event for event in page_events if event[0] > now_ms
                )
                fetched += len(items)
                total_value = tx_data.get("total")
                total = total_value if isinstance(total_value, int) else total
                if sum(points for _, points in unlock_events) >= frozen_points:
                    break
                if total is not None and fetched >= total:
                    break
                if page_events and max(ts for ts, _ in page_events) <= now_ms:
                    break
        next_unlock_at, unlock_schedule = _daily_unlock_schedule(
            unlock_events, now_ms
        )

        sys_unread = int(msg_data.get("systemMessageUnreadNum") or 0)
        fol_unread = int(msg_data.get("followingMessageUnreadNum") or 0)
        com_unread = int(msg_data.get("commentMessageUnreadNum") or 0)
        act_unread = int(msg_data.get("activityMessageUnreadNum") or 0)
        mod_unread = int(msg_data.get("modelMessageUnreadNum") or 0)

        return NexprintAccountData(
            user_id=str(user_data.get("userId") or "unknown"),
            nickname=str(
                user_data.get("nickname")
                or user_data.get("userName")
                or self._email
                or "Nexprint User"
            ),
            email=user_data.get("email"),
            country_name=user_data.get("countryName"),
            avatar_url=user_data.get("avatarUrl"),
            printers=printers,
            following=int(stats.get("userFollowCount") or 0),
            followers=int(stats.get("userFollowerCount") or 0),
            published_models=int(stats.get("userPublishedModelCount") or 0),
            total_likes=int(stats.get("userGetStarPeopleCount") or 0),
            total_favorites=int(stats.get("userGetFavoritePeopleCount") or 0),
            total_downloads=int(stats.get("userGetDownloadCount") or 0),
            total_prints=int(stats.get("userGetPrintCount") or 0),
            points_balance=int(
                points.get("totalPoints") or stats.get("userCreditNow") or 0
            ),
            available_points=int(
                points.get("availablePoints") or stats.get("availablePoints") or 0
            ),
            frozen_points=frozen_points,
            frozen_unlocks_at=frozen_unlocks_at,
            next_unlock_at=next_unlock_at,
            unlock_schedule=unlock_schedule,
            expiring_points=int(points.get("expiringPointsThisMonth") or 0),
            chests_available=_count_chests(chests_data),
            wallet_available=float(wallet.get("availableAmount") or 0),
            wallet_total_earned=float(wallet.get("totalEarned") or 0),
            wallet_withdrawn=float(wallet.get("withdrawAmount") or 0),
            wallet_pending_withdrawal=float(wallet.get("pendingWithdrawAmount") or 0),
            wallet_withdraw_count=int(wallet.get("withdrawCount") or 0),
            vouchers_available=len(available_vouchers),
            vouchers_used=sum(
                1 for voucher in vouchers if voucher["status"] == "USED"
            ),
            available_vouchers=available_vouchers,
            best_voucher=best_voucher,
            models_in_review=len(review_models),
            models_failed=len(failed_models),
            review_models=review_models,
            failed_models=failed_models,
            unread_messages_total=(
                sys_unread + fol_unread + com_unread + act_unread + mod_unread
            ),
            unread_system=sys_unread,
            unread_comments=com_unread,
            unread_following=fol_unread,
            unread_activity=act_unread,
            unread_models=mod_unread,
            raw_user_data=dashboard_root,
        )

    async def async_search_models(
        self, keyword: str, page_no: int = 1, page_size: int = DEFAULT_PAGE_SIZE
    ) -> NexprintSearchResult:
        """Query the Nexprint model search gateway."""
        data = await self._async_request(
            "GET",
            ENDPOINT_SEARCH,
            require_auth=False,
            params={
                "keyword": keyword,
                "pageNo": str(page_no),
                "pageSize": str(page_size),
            },
        )
        raw_list = data.get("list") or data.get("records") or []
        total = int(data.get("total") or len(raw_list))
        models: list[NexprintModelSummary] = []

        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            item = entry.get("model") if isinstance(entry.get("model"), dict) else entry
            public_id = str(item.get("modelId") or item.get("id") or "")
            internal_id = str(item.get("id") or public_id)
            title = str(item.get("modelName") or item.get("name") or "Unknown Model")
            author_obj = (
                item.get("author") if isinstance(item.get("author"), dict) else {}
            )
            author = (
                item.get("authorName")
                or author_obj.get("nickname")
                or item.get("authorUserId")
            )
            stats = (
                item.get("statistics")
                if isinstance(item.get("statistics"), dict)
                else {}
            )
            models.append(
                NexprintModelSummary(
                    model_id=internal_id,
                    public_id=public_id,
                    title=title,
                    author=str(author) if author else None,
                    url=f"{BASE_URL}/en/models/{public_id}" if public_id else None,
                    downloads=int(stats.get("staticsModelDownloadCount") or 0),
                    likes=int(stats.get("staticsModelStarPeoPleCount") or 0),
                )
            )

        return NexprintSearchResult(keyword=keyword, total=total, models=models)
