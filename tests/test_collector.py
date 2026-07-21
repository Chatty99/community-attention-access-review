from __future__ import annotations

import unittest
from collections.abc import Mapping
from datetime import UTC, datetime

from community_access_review.collector import Collector
from community_access_review.minimize import MinimizationError
from community_access_review.policy import APPROVED_SUBREDDITS, PolicyError, SourcePolicy, Stream
from community_access_review.store import MinimizedStore

OBSERVED_AT = datetime(2026, 1, 2, 15, 30, tzinfo=UTC)


class EmptyTransport:
    def __init__(self) -> None:
        self.requests: list[tuple[str, Stream, str | None]] = []

    def read_listing(
        self,
        *,
        subreddit: str,
        stream: Stream,
        after: str | None = None,
    ) -> Mapping[str, object]:
        self.requests.append((subreddit, stream, after))
        return {"data": {"children": []}}


class FailAfterFirstTransport(EmptyTransport):
    def read_listing(
        self,
        *,
        subreddit: str,
        stream: Stream,
        after: str | None = None,
    ) -> Mapping[str, object]:
        self.requests.append((subreddit, stream, after))
        if len(self.requests) > 1:
            raise RuntimeError("synthetic_transport_failure")
        return _post_document(subreddit=subreddit)


class CollectorTests(unittest.TestCase):
    def test_run_once_is_exactly_one_page_per_fixed_source(self) -> None:
        transport = EmptyTransport()
        policy = _live_policy()
        with MinimizedStore(":memory:") as store:
            summary = Collector(
                transport=transport,
                store=store,
                policy=policy,
                author_hmac_key=b"k" * 32,
                allowed_symbols=frozenset({"ZZQQ"}),
            ).run_once(observed_at=OBSERVED_AT)

        expected = [
            (subreddit, stream, None)
            for subreddit in APPROVED_SUBREDDITS
            for stream in ("posts", "comments")
        ]
        self.assertEqual(transport.requests, expected)
        self.assertEqual(summary.request_count, 14)
        self.assertEqual(summary.observation_count, 0)
        self.assertEqual(summary.tombstone_count, 0)
        self.assertEqual(summary.applied_observation_count, 0)
        self.assertEqual(summary.applied_tombstone_count, 0)

    def test_inactive_policy_stops_before_transport_access(self) -> None:
        transport = EmptyTransport()
        with MinimizedStore(":memory:") as store:
            collector = Collector(
                transport=transport,
                store=store,
                policy=SourcePolicy(),
                author_hmac_key=b"k" * 32,
                allowed_symbols=frozenset({"ZZQQ"}),
            )
            with self.assertRaisesRegex(PolicyError, "written_approval_not_configured"):
                collector.run_once()
        self.assertEqual(transport.requests, [])

    def test_invalid_preflight_input_stops_before_transport_access(self) -> None:
        transport = EmptyTransport()
        with MinimizedStore(":memory:") as store:
            collector = Collector(
                transport=transport,
                store=store,
                policy=_live_policy(),
                author_hmac_key=b"k" * 32,
                allowed_symbols=frozenset({"BAD!"}),
            )
            with self.assertRaisesRegex(MinimizationError, "symbol_allowlist_invalid"):
                collector.run_once(observed_at=OBSERVED_AT)
        self.assertEqual(transport.requests, [])

    def test_failed_source_run_writes_no_partial_state(self) -> None:
        transport = FailAfterFirstTransport()
        with MinimizedStore(":memory:") as store:
            collector = Collector(
                transport=transport,
                store=store,
                policy=_live_policy(),
                author_hmac_key=b"k" * 32,
                allowed_symbols=frozenset({"ZZQQ"}),
            )
            with self.assertRaisesRegex(RuntimeError, "synthetic_transport_failure"):
                collector.run_once(observed_at=OBSERVED_AT)
            self.assertEqual(store.current_records(), ())
            self.assertEqual(store.tombstones(), ())
        self.assertEqual(len(transport.requests), 2)

    def test_response_source_mismatch_writes_no_state(self) -> None:
        class WrongSourceTransport(EmptyTransport):
            def read_listing(
                self,
                *,
                subreddit: str,
                stream: Stream,
                after: str | None = None,
            ) -> Mapping[str, object]:
                self.requests.append((subreddit, stream, after))
                return _post_document(subreddit="stocks")

        transport = WrongSourceTransport()
        with MinimizedStore(":memory:") as store:
            collector = Collector(
                transport=transport,
                store=store,
                policy=_live_policy(),
                author_hmac_key=b"k" * 32,
                allowed_symbols=frozenset({"ZZQQ"}),
            )
            with self.assertRaisesRegex(MinimizationError, "subreddit_source_mismatch"):
                collector.run_once(observed_at=OBSERVED_AT)
            self.assertEqual(store.current_records(), ())


def _live_policy() -> SourcePolicy:
    return SourcePolicy(
        live_enabled=True,
        approval_reference="synthetic-review-reference",
    )


def _post_document(*, subreddit: str) -> dict[str, object]:
    return {
        "data": {
            "children": [
                {
                    "kind": "t3",
                    "data": {
                        "name": "t3_synthetic001",
                        "subreddit": subreddit,
                        "title": "Synthetic ZZQQ stock discussion",
                        "selftext": "Invented body about $ZZQQ.",
                        "num_comments": 4,
                        "created_utc": 1_700_000_000,
                        "edited": False,
                        "author": "SyntheticAuthor001",
                        "removed_by_category": None,
                        "score": 7,
                    },
                }
            ]
        }
    }


if __name__ == "__main__":
    unittest.main()
