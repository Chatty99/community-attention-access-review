"""OAuth transport restricted to the proposed read-only listing operations."""

from __future__ import annotations

import base64
import json
import math
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol, cast

from community_access_review.policy import SourcePolicy, Stream
from community_access_review.rate_limit import Clock, SystemClock, WindowRateLimiter

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_ORIGIN = "https://oauth.reddit.com"
MAX_TOKEN_BYTES = 64 * 1024
MAX_LISTING_BYTES = 2 * 1024 * 1024
_AFTER = re.compile(r"^[A-Za-z0-9_]{1,100}$")
_BEARER_TOKEN = re.compile(r"^[A-Za-z0-9._~+/-]+={0,2}$")


class TransportError(RuntimeError):
    """Stable error that never includes response bodies, tokens, or URLs."""


class AuthenticationError(TransportError):
    pass


class ApiRateLimitError(TransportError):
    def __init__(self, retry_after: str | None) -> None:
        self.retry_after = retry_after
        super().__init__("api_rate_limited")


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class HttpClient(Protocol):
    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> HttpResponse: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> None:
        return None


class UrllibHttpClient:
    """Small standard-library client with redirects disabled."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirect(),
        )

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> HttpResponse:
        request = urllib.request.Request(
            url,
            data=body,
            headers=dict(headers),
            method=method,
        )
        try:
            with self._opener.open(request, timeout=timeout_seconds) as response:
                payload = response.read(max_response_bytes + 1)
                if len(payload) > max_response_bytes:
                    raise TransportError("response_too_large")
                return HttpResponse(
                    status=cast(int, response.status),
                    headers={key.lower(): value for key, value in response.headers.items()},
                    body=payload,
                )
        except urllib.error.HTTPError as exc:
            return HttpResponse(
                status=exc.code,
                headers={key.lower(): value for key, value in exc.headers.items()},
                body=b"",
            )
        except (OSError, urllib.error.URLError) as exc:
            raise TransportError("network_request_failed") from exc


@dataclass(frozen=True, slots=True)
class OAuthCredentials:
    client_id: str
    client_secret: str = field(repr=False)
    user_agent: str

    def __post_init__(self) -> None:
        for name, value in (
            ("client_id", self.client_id),
            ("client_secret", self.client_secret),
            ("user_agent", self.user_agent),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name}_invalid")
            if _contains_control_character(value):
                raise ValueError(f"{name}_contains_control_character")


@dataclass(frozen=True, slots=True)
class _AccessToken:
    value: str = field(repr=False)
    expires_at: float


class RedditOAuthTransport:
    """Read two fixed listing resources through proposed OAuth access."""

    def __init__(
        self,
        *,
        credentials: OAuthCredentials,
        policy: SourcePolicy,
        http: HttpClient | None = None,
        clock: Clock | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        policy.assert_live_allowed()
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
            or timeout_seconds > 30
        ):
            raise ValueError("timeout_out_of_bounds")
        self._credentials = credentials
        self._policy = policy
        self._http = UrllibHttpClient() if http is None else http
        self._clock = SystemClock() if clock is None else clock
        self._timeout = timeout_seconds
        self._token: _AccessToken | None = None
        self._limiter = WindowRateLimiter(
            minimum_interval_seconds=policy.minimum_interval_seconds,
            hard_limit=policy.hard_limit,
            window_seconds=policy.window_seconds,
            clock=self._clock,
        )

    def read_listing(
        self,
        *,
        subreddit: str,
        stream: Stream,
        after: str | None = None,
    ) -> Mapping[str, object]:
        community = self._policy.subreddit(subreddit)
        selected_stream = self._policy.stream(stream)
        if after is not None and _AFTER.fullmatch(after) is None:
            raise ValueError("after_cursor_invalid")

        endpoint = "new" if selected_stream == "posts" else "comments"
        query: dict[str, str | int] = {"limit": 100, "raw_json": 1}
        if after is not None:
            query["after"] = after
        url = f"{API_ORIGIN}/r/{community}/{endpoint}?{urllib.parse.urlencode(query)}"

        token = self._access_token()
        self._limiter.acquire()
        response = self._http.request(
            method="GET",
            url=url,
            headers={
                "Authorization": f"bearer {token}",
                "User-Agent": self._credentials.user_agent,
                "Accept": "application/json",
            },
            body=None,
            timeout_seconds=self._timeout,
            max_response_bytes=MAX_LISTING_BYTES,
        )
        return _listing_response(response)

    def _access_token(self) -> str:
        now = self._clock.monotonic()
        if self._token is not None and self._token.expires_at - 60 > now:
            return self._token.value

        encoded = base64.b64encode(
            f"{self._credentials.client_id}:{self._credentials.client_secret}".encode()
        ).decode("ascii")
        self._limiter.acquire()
        response = self._http.request(
            method="POST",
            url=TOKEN_URL,
            headers={
                "Authorization": f"Basic {encoded}",
                "User-Agent": self._credentials.user_agent,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            body=b"grant_type=client_credentials",
            timeout_seconds=self._timeout,
            max_response_bytes=MAX_TOKEN_BYTES,
        )
        if response.status in {401, 403}:
            raise AuthenticationError("oauth_authentication_failed")
        if response.status == 429:
            raise ApiRateLimitError(response.headers.get("retry-after"))
        if not 200 <= response.status < 300:
            raise TransportError("oauth_token_request_failed")

        document = _json_object(response.body, max_bytes=MAX_TOKEN_BYTES)
        value = document.get("access_token")
        expires_in = document.get("expires_in")
        if (
            not isinstance(value, str)
            or not 10 <= len(value) <= 4096
            or _contains_control_character(value)
            or _BEARER_TOKEN.fullmatch(value) is None
        ):
            raise AuthenticationError("oauth_token_response_invalid")
        if not isinstance(expires_in, int) or not 60 <= expires_in <= 86_400:
            raise AuthenticationError("oauth_token_response_invalid")
        self._token = _AccessToken(value=value, expires_at=now + expires_in)
        return value


def _listing_response(response: HttpResponse) -> Mapping[str, object]:
    if response.status in {401, 403}:
        raise AuthenticationError("oauth_access_rejected")
    if response.status == 429:
        raise ApiRateLimitError(response.headers.get("retry-after"))
    if 300 <= response.status < 400:
        raise TransportError("redirect_rejected")
    if not 200 <= response.status < 300:
        raise TransportError("listing_request_failed")
    return _json_object(response.body, max_bytes=MAX_LISTING_BYTES)


def _json_object(payload: bytes, *, max_bytes: int) -> Mapping[str, object]:
    if not payload or len(payload) > max_bytes:
        raise TransportError("json_response_size_invalid")
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise TransportError("json_response_invalid") from exc
    if not isinstance(value, dict):
        raise TransportError("json_response_not_object")
    return cast(Mapping[str, object], value)


def _contains_control_character(value: str) -> bool:
    return any(unicodedata.category(character) == "Cc" for character in value)
