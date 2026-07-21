from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime, timedelta
from typing import cast

from community_access_review.minimize import (
    MinimizationError,
    extract_tickers,
    minimize_listing,
    validate_minimization_preflight,
)
from community_access_review.models import (
    MAX_SOURCE_CLOCK_SKEW,
    DeletionTombstone,
    MinimizedObservation,
)
from community_access_review.policy import PolicyError, SourcePolicy

OBSERVED_AT = datetime(2026, 1, 2, 15, 30, tzinfo=UTC)
KEY = b"k" * 32
SYMBOLS = frozenset({"NOPE", "ZZQQ"})


class MinimizationTests(unittest.TestCase):
    def test_post_is_reduced_to_the_exact_persistent_schema(self) -> None:
        records = minimize_listing(
            _post_document(),
            expected_subreddit="stocks",
            expected_stream="posts",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertIsInstance(record, MinimizedObservation)
        assert isinstance(record, MinimizedObservation)
        self.assertEqual(record.tickers, ("ZZQQ",))
        self.assertEqual(
            set(record.to_record()),
            {
                "record_type",
                "source_key",
                "thread_key",
                "object_type",
                "channel_key",
                "revision_key",
                "published_at",
                "updated_at",
                "observed_at",
                "author_key",
                "tickers",
                "score",
                "comment_count",
            },
        )
        serialized = json.dumps(record.to_record(), sort_keys=True)
        for forbidden in (
            "SyntheticAuthor001",
            "Synthetic discussion title",
            "invented body",
            "t3_synthetic001",
            "/r/stocks/comments/synthetic001",
        ):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(len(record.source_key), 64)
        self.assertNotEqual(record.source_key, record.author_key)

    def test_edit_keeps_source_key_and_changes_revision(self) -> None:
        original = minimize_listing(
            _post_document(),
            expected_subreddit="stocks",
            expected_stream="posts",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )[0]
        edited = minimize_listing(
            _post_document(selftext="Synthetic edited body about $ZZQQ", edited=1_700_000_100),
            expected_subreddit="stocks",
            expected_stream="posts",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )[0]
        self.assertIsInstance(original, MinimizedObservation)
        self.assertIsInstance(edited, MinimizedObservation)
        assert isinstance(original, MinimizedObservation)
        assert isinstance(edited, MinimizedObservation)
        self.assertEqual(original.source_key, edited.source_key)
        self.assertNotEqual(original.revision_key, edited.revision_key)

    def test_deleted_item_becomes_content_free_tombstone(self) -> None:
        record = minimize_listing(
            _post_document(author="[deleted]", selftext="[deleted]"),
            expected_subreddit="stocks",
            expected_stream="posts",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )[0]
        self.assertIsInstance(record, DeletionTombstone)
        assert isinstance(record, DeletionTombstone)
        self.assertEqual(
            set(record.to_record()),
            {"record_type", "source_key", "last_source_timestamp", "observed_at"},
        )

    def test_unapproved_community_is_rejected(self) -> None:
        with self.assertRaisesRegex(PolicyError, "subreddit_not_allowlisted"):
            minimize_listing(
                _post_document(subreddit="all"),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_listing_page_is_bounded(self) -> None:
        child = _post_document()["data"]
        assert isinstance(child, dict)
        children = child["children"]
        assert isinstance(children, list)
        document: dict[str, object] = {"data": {"children": children * 101}}
        with self.assertRaisesRegex(MinimizationError, "listing_children_invalid"):
            minimize_listing(
                document,
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_ticker_resolution_is_local_and_allowlisted(self) -> None:
        self.assertEqual(
            extract_tickers(
                "Bought $ZZQQ; NOPE is mentioned without financial context.",
                allowed_symbols=SYMBOLS,
            ),
            ("NOPE", "ZZQQ"),
        )
        self.assertEqual(
            extract_tickers("Ordinary uppercase NOPE", allowed_symbols=SYMBOLS),
            (),
        )

    def test_preflight_validates_every_caller_owned_input(self) -> None:
        validate_minimization_preflight(
            expected_subreddit="stocks",
            expected_stream="posts",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )

        invalid_inputs: tuple[tuple[str, dict[str, object]], ...] = (
            ("expected_subreddit_invalid", {"expected_subreddit": cast(str, 7)}),
            ("expected_stream_invalid", {"expected_stream": cast(str, 7)}),
            (
                "observed_at_not_timezone_aware",
                {"observed_at": datetime(2026, 1, 2, 15, 30)},
            ),
            ("author_hmac_key_type_invalid", {"author_hmac_key": cast(bytes, bytearray(KEY))}),
            ("author_hmac_key_too_short", {"author_hmac_key": b"short"}),
            (
                "symbol_allowlist_invalid",
                {"allowed_symbols": cast(frozenset[str], {"ZZQQ"})},
            ),
            (
                "symbol_allowlist_invalid",
                {"allowed_symbols": cast(frozenset[str], frozenset({7}))},
            ),
        )
        defaults: dict[str, object] = {
            "expected_subreddit": "stocks",
            "expected_stream": "posts",
            "observed_at": OBSERVED_AT,
            "author_hmac_key": KEY,
            "allowed_symbols": SYMBOLS,
            "policy": SourcePolicy(),
        }
        for code, override in invalid_inputs:
            with self.subTest(code=code, override=override):
                arguments = defaults | override
                with self.assertRaisesRegex(MinimizationError, code):
                    validate_minimization_preflight(
                        expected_subreddit=cast(str, arguments["expected_subreddit"]),
                        expected_stream=cast(str, arguments["expected_stream"]),
                        observed_at=cast(datetime, arguments["observed_at"]),
                        author_hmac_key=cast(bytes, arguments["author_hmac_key"]),
                        allowed_symbols=cast(frozenset[str], arguments["allowed_symbols"]),
                        policy=cast(SourcePolicy, arguments["policy"]),
                    )

        with self.assertRaisesRegex(PolicyError, "subreddit_not_allowlisted"):
            validate_minimization_preflight(
                expected_subreddit="all",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )
        with self.assertRaisesRegex(PolicyError, "stream_not_allowlisted"):
            validate_minimization_preflight(
                expected_subreddit="stocks",
                expected_stream="new",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_listing_kind_must_match_the_requested_stream(self) -> None:
        with self.assertRaisesRegex(MinimizationError, "listing_kind_stream_mismatch"):
            minimize_listing(
                _post_document(child_kind="t1"),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_source_fullname_kind_must_match_the_requested_stream(self) -> None:
        with self.assertRaisesRegex(MinimizationError, "source_fullname_kind_mismatch"):
            minimize_listing(
                _post_document(name="t1_synthetic001"),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_item_subreddit_must_match_the_requested_subreddit(self) -> None:
        with self.assertRaisesRegex(MinimizationError, "subreddit_source_mismatch"):
            minimize_listing(
                _post_document(subreddit="investing"),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_comment_thread_fullname_must_be_a_post(self) -> None:
        with self.assertRaisesRegex(MinimizationError, "thread_fullname_kind_mismatch"):
            minimize_listing(
                _comment_document(link_id="t1_parentcomment"),
                expected_subreddit="stocks",
                expected_stream="comments",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_comment_is_bound_to_the_requested_comment_stream(self) -> None:
        record = minimize_listing(
            _comment_document(),
            expected_subreddit="stocks",
            expected_stream="comments",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )[0]
        self.assertIsInstance(record, MinimizedObservation)
        assert isinstance(record, MinimizedObservation)
        self.assertEqual(record.object_type, "comment")
        self.assertEqual(record.comment_count, 0)
        self.assertNotEqual(record.source_key, record.thread_key)

    def test_source_timestamp_accepts_the_exact_clock_skew_boundary(self) -> None:
        boundary = OBSERVED_AT + MAX_SOURCE_CLOCK_SKEW
        record = minimize_listing(
            _post_document(
                created_utc=(boundary - timedelta(seconds=1)).timestamp(),
                edited=boundary.timestamp(),
            ),
            expected_subreddit="stocks",
            expected_stream="posts",
            observed_at=OBSERVED_AT,
            author_hmac_key=KEY,
            allowed_symbols=SYMBOLS,
            policy=SourcePolicy(),
        )[0]
        self.assertIsInstance(record, MinimizedObservation)
        assert isinstance(record, MinimizedObservation)
        self.assertEqual(record.updated_at, boundary)

    def test_source_timestamp_rejects_any_time_beyond_clock_skew(self) -> None:
        beyond_boundary = OBSERVED_AT + MAX_SOURCE_CLOCK_SKEW + timedelta(seconds=1)
        with self.assertRaisesRegex(MinimizationError, "observed_before_updated"):
            minimize_listing(
                _post_document(created_utc=beyond_boundary.timestamp()),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_future_deleted_item_uses_the_tombstone_timestamp_error(self) -> None:
        beyond_boundary = OBSERVED_AT + MAX_SOURCE_CLOCK_SKEW + timedelta(seconds=1)
        with self.assertRaisesRegex(
            MinimizationError,
            "observed_before_last_source_timestamp",
        ):
            minimize_listing(
                _post_document(
                    author="[deleted]",
                    selftext="[deleted]",
                    created_utc=beyond_boundary.timestamp(),
                ),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )

    def test_edited_timestamp_cannot_precede_published_timestamp(self) -> None:
        with self.assertRaisesRegex(MinimizationError, "edited_before_published"):
            minimize_listing(
                _post_document(created_utc=1_700_000_100, edited=1_700_000_099),
                expected_subreddit="stocks",
                expected_stream="posts",
                observed_at=OBSERVED_AT,
                author_hmac_key=KEY,
                allowed_symbols=SYMBOLS,
                policy=SourcePolicy(),
            )


def _post_document(*, child_kind: object = "t3", **overrides: object) -> dict[str, object]:
    raw: dict[str, object] = {
        "name": "t3_synthetic001",
        "subreddit": "stocks",
        "title": "Synthetic discussion title: ZZQQ stock",
        "selftext": "An invented body mentions $ZZQQ.",
        "num_comments": 4,
        "created_utc": 1_700_000_000,
        "edited": False,
        "author": "SyntheticAuthor001",
        "removed_by_category": None,
        "permalink": "/r/stocks/comments/synthetic001",
        "score": 7,
    }
    raw.update(overrides)
    document: dict[str, object] = {
        "data": {
            "children": [
                {
                    "kind": child_kind,
                    "data": raw,
                }
            ]
        }
    }
    return document


def _comment_document(**overrides: object) -> dict[str, object]:
    raw: dict[str, object] = {
        "name": "t1_synthetic001",
        "link_id": "t3_syntheticpost",
        "subreddit": "stocks",
        "body": "An invented comment mentions $ZZQQ.",
        "created_utc": 1_700_000_000,
        "edited": False,
        "author": "SyntheticAuthor001",
        "removed_by_category": None,
        "score": 7,
    }
    raw.update(overrides)
    return {"data": {"children": [{"kind": "t1", "data": raw}]}}


if __name__ == "__main__":
    unittest.main()
