from __future__ import annotations

import json
import math
import unittest
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from unittest.mock import patch

from community_access_review.policy import PolicyError, SourcePolicy
from community_access_review.transport import (
    API_ORIGIN,
    TOKEN_URL,
    ApiRateLimitError,
    AuthenticationError,
    HttpResponse,
    OAuthCredentials,
    RedditOAuthTransport,
    TransportError,
    UrllibHttpClient,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@dataclass(frozen=True, slots=True)
class CapturedRequest:
    method: str
    url: str
    headers: Mapping[str, str]
    body: bytes | None
    timeout_seconds: float
    max_response_bytes: int


class FakeHttp:
    def __init__(self, responses: list[HttpResponse]) -> None:
        self.responses = responses.copy()
        self.requests: list[CapturedRequest] = []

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
        self.requests.append(
            CapturedRequest(
                method=method,
                url=url,
                headers=dict(headers),
                body=body,
                timeout_seconds=timeout_seconds,
                max_response_bytes=max_response_bytes,
            )
        )
        if not self.responses:
            raise AssertionError("unexpected synthetic HTTP request")
        return self.responses.pop(0)


class RedditOAuthTransportTests(unittest.TestCase):
    def test_only_token_post_and_allowlisted_listing_get_are_issued(self) -> None:
        transport, http = _transport([_token_response(), _listing_response()])
        document = transport.read_listing(subreddit="stocks", stream="posts")
        self.assertIn("data", document)
        self.assertEqual(len(http.requests), 2)

        token_request, listing_request = http.requests
        self.assertEqual((token_request.method, token_request.url), ("POST", TOKEN_URL))
        self.assertEqual(token_request.body, b"grant_type=client_credentials")
        self.assertEqual(listing_request.method, "GET")
        self.assertIsNone(listing_request.body)
        parsed = urllib.parse.urlparse(listing_request.url)
        self.assertEqual(f"{parsed.scheme}://{parsed.netloc}", API_ORIGIN)
        self.assertEqual(parsed.path, "/r/stocks/new")
        self.assertEqual(
            urllib.parse.parse_qs(parsed.query),
            {"limit": ["100"], "raw_json": ["1"]},
        )

    def test_access_token_is_cached(self) -> None:
        transport, http = _transport([_token_response(), _listing_response(), _listing_response()])
        transport.read_listing(subreddit="stocks", stream="posts")
        transport.read_listing(subreddit="investing", stream="comments")
        self.assertEqual([request.method for request in http.requests], ["POST", "GET", "GET"])
        self.assertTrue(http.requests[-1].url.startswith(f"{API_ORIGIN}/r/investing/comments?"))

    def test_allowlisted_underscore_and_digit_names_build_exact_paths(self) -> None:
        transport, http = _transport(
            [_token_response(), _listing_response(), _listing_response()]
        )
        transport.read_listing(subreddit="stocks_picks", stream="posts")
        transport.read_listing(subreddit="theraceto10million", stream="comments")
        self.assertEqual(
            [urllib.parse.urlparse(request.url).path for request in http.requests[1:]],
            ["/r/stocks_picks/new", "/r/theraceto10million/comments"],
        )

    def test_scope_and_cursor_are_validated_before_network_access(self) -> None:
        transport, http = _transport([])
        with self.assertRaisesRegex(PolicyError, "subreddit_not_allowlisted"):
            transport.read_listing(subreddit="all", stream="posts")
        with self.assertRaisesRegex(ValueError, "after_cursor_invalid"):
            transport.read_listing(subreddit="stocks", stream="posts", after="bad/cursor")
        self.assertEqual(http.requests, [])

    def test_listing_rate_limit_stops_without_retry(self) -> None:
        transport, http = _transport(
            [
                _token_response(),
                HttpResponse(status=429, headers={"retry-after": "9"}, body=b"ignored"),
            ]
        )
        with self.assertRaises(ApiRateLimitError) as raised:
            transport.read_listing(subreddit="stocks", stream="posts")
        self.assertEqual(raised.exception.retry_after, "9")
        self.assertEqual(len(http.requests), 2)

    def test_authentication_failures_stop_without_retry(self) -> None:
        token_transport, token_http = _transport(
            [HttpResponse(status=401, headers={}, body=b"ignored")]
        )
        with self.assertRaisesRegex(AuthenticationError, "oauth_authentication_failed"):
            token_transport.read_listing(subreddit="stocks", stream="posts")
        self.assertEqual(len(token_http.requests), 1)

        listing_transport, listing_http = _transport(
            [_token_response(), HttpResponse(status=403, headers={}, body=b"ignored")]
        )
        with self.assertRaisesRegex(AuthenticationError, "oauth_access_rejected"):
            listing_transport.read_listing(subreddit="stocks", stream="posts")
        self.assertEqual(len(listing_http.requests), 2)

    def test_redirect_and_malformed_json_stop_without_retry(self) -> None:
        redirect_transport, redirect_http = _transport(
            [_token_response(), HttpResponse(status=302, headers={}, body=b"")]
        )
        with self.assertRaisesRegex(TransportError, "redirect_rejected"):
            redirect_transport.read_listing(subreddit="stocks", stream="posts")
        self.assertEqual(len(redirect_http.requests), 2)

        malformed_transport, malformed_http = _transport(
            [_token_response(), HttpResponse(status=200, headers={}, body=b"not-json")]
        )
        with self.assertRaisesRegex(TransportError, "json_response_invalid"):
            malformed_transport.read_listing(subreddit="stocks", stream="posts")
        self.assertEqual(len(malformed_http.requests), 2)

    def test_inactive_policy_prevents_transport_construction(self) -> None:
        with self.assertRaisesRegex(PolicyError, "written_approval_not_configured"):
            RedditOAuthTransport(
                credentials=_credentials(),
                policy=SourcePolicy(),
                http=FakeHttp([]),
                clock=FakeClock(),
            )

    def test_nonfinite_timeout_is_rejected_before_transport_use(self) -> None:
        for timeout in (math.nan, math.inf, -math.inf, True):
            with (
                self.subTest(timeout=timeout),
                self.assertRaisesRegex(ValueError, "timeout_out_of_bounds"),
            ):
                RedditOAuthTransport(
                    credentials=_credentials(),
                    policy=SourcePolicy(
                        live_enabled=True,
                        approval_reference="synthetic-review-reference",
                    ),
                    http=FakeHttp([]),
                    clock=FakeClock(),
                    timeout_seconds=timeout,
                )

    def test_default_http_client_disables_proxy_discovery(self) -> None:
        with patch("community_access_review.transport.urllib.request.build_opener") as build_opener:
            UrllibHttpClient()
        handlers = build_opener.call_args.args
        self.assertEqual(len(handlers), 2)
        self.assertIsInstance(handlers[0], urllib.request.ProxyHandler)
        self.assertEqual(handlers[0].proxies, {})
        self.assertIsInstance(handlers[1], urllib.request.HTTPRedirectHandler)

    def test_credentials_reject_control_characters_before_transport_use(self) -> None:
        with self.assertRaisesRegex(ValueError, "client_id_contains_control_character"):
            OAuthCredentials(
                client_id="client\r\ninjected",
                client_secret="s" * 32,
                user_agent="market-attention-research/0.2",
            )
        with self.assertRaisesRegex(ValueError, "client_secret_contains_control_character"):
            OAuthCredentials(
                client_id="c" * 16,
                client_secret="secret\x00value",
                user_agent="market-attention-research/0.2",
            )
        with self.assertRaisesRegex(ValueError, "user_agent_contains_control_character"):
            OAuthCredentials(
                client_id="c" * 16,
                client_secret="s" * 32,
                user_agent="market-attention-research/0.2\tinvalid",
            )

    def test_token_control_characters_stop_before_authorization_forwarding(self) -> None:
        for control in ("\x00", "\t", "\r", "\n", "\x85"):
            with self.subTest(control=repr(control)):
                body = json.dumps(
                    {
                        "access_token": f"{'t' * 20}{control}injected",
                        "expires_in": 3_600,
                    }
                ).encode()
                transport, http = _transport(
                    [
                        HttpResponse(status=200, headers={}, body=body),
                        _listing_response(),
                    ]
                )
                with self.assertRaisesRegex(
                    AuthenticationError,
                    "oauth_token_response_invalid",
                ):
                    transport.read_listing(subreddit="stocks", stream="posts")
                self.assertEqual(len(http.requests), 1)


def _transport(responses: list[HttpResponse]) -> tuple[RedditOAuthTransport, FakeHttp]:
    http = FakeHttp(responses)
    transport = RedditOAuthTransport(
        credentials=_credentials(),
        policy=SourcePolicy(
            live_enabled=True,
            approval_reference="synthetic-review-reference",
        ),
        http=http,
        clock=FakeClock(),
    )
    return transport, http


def _credentials() -> OAuthCredentials:
    return OAuthCredentials(
        client_id="c" * 16,
        client_secret="s" * 32,
        user_agent="market-attention-research/0.2 by synthetic-reviewer",
    )


def _token_response() -> HttpResponse:
    body = json.dumps({"access_token": "t" * 20, "expires_in": 3_600}).encode()
    return HttpResponse(status=200, headers={}, body=body)


def _listing_response() -> HttpResponse:
    body = json.dumps({"data": {"children": []}}).encode()
    return HttpResponse(status=200, headers={}, body=body)


if __name__ == "__main__":
    unittest.main()
