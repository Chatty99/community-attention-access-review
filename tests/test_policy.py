from __future__ import annotations

import math
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast

from community_access_review.config import ConfigurationError, RuntimeConfig
from community_access_review.models import (
    MAX_SOURCE_CLOCK_SKEW,
    DeletionTombstone,
    MinimizedObservation,
    ObjectType,
)
from community_access_review.policy import APPROVED_SUBREDDITS, PolicyError, SourcePolicy

NOW = datetime(2026, 1, 2, 15, 30, tzinfo=UTC)


class SourcePolicyTests(unittest.TestCase):
    def test_default_policy_fails_closed(self) -> None:
        with self.assertRaisesRegex(PolicyError, "written_approval_not_configured"):
            SourcePolicy().assert_live_allowed()

    def test_exact_community_and_stream_scope(self) -> None:
        policy = SourcePolicy()
        self.assertEqual(
            APPROVED_SUBREDDITS,
            (
                "investing",
                "stocks",
                "stocks_picks",
                "stockmarket",
                "theraceto10million",
                "theraceto1million",
                "wallstreetbets",
            ),
        )
        self.assertEqual(policy.subreddit(" StockMarket "), "stockmarket")
        self.assertEqual(policy.subreddit(" Stocks_Picks "), "stocks_picks")
        self.assertEqual(policy.subreddit(" TheRaceTo10Million "), "theraceto10million")
        self.assertEqual(policy.subreddit(" TheRaceTo1Million "), "theraceto1million")
        self.assertEqual(policy.stream("posts"), "posts")
        self.assertEqual(policy.stream("comments"), "comments")
        with self.assertRaisesRegex(PolicyError, "subreddit_not_allowlisted"):
            policy.subreddit("all")
        with self.assertRaisesRegex(PolicyError, "stream_not_allowlisted"):
            policy.stream("search")

    def test_submitted_limits_cannot_be_relaxed(self) -> None:
        policy = SourcePolicy()
        self.assertEqual(policy.minimum_interval_seconds, 3.2)
        self.assertEqual(policy.hard_limit, 19)
        with self.assertRaisesRegex(ValueError, "minimum_interval_below_submitted_limit"):
            SourcePolicy(minimum_interval_seconds=3.1)
        with self.assertRaisesRegex(ValueError, "hard_limit_out_of_bounds"):
            SourcePolicy(hard_limit=20)
        with self.assertRaisesRegex(ValueError, "window_too_short"):
            SourcePolicy(window_seconds=59.0)

    def test_nonfinite_boolean_and_control_values_are_rejected(self) -> None:
        for value in ("false", 1, object()):
            with (
                self.subTest(live_enabled=repr(value)),
                self.assertRaisesRegex(ValueError, "live_enabled_not_boolean"),
            ):
                SourcePolicy(live_enabled=cast(bool, value))
        for value in (math.nan, math.inf, -math.inf, True):
            with (
                self.subTest(minimum_interval=value),
                self.assertRaisesRegex(ValueError, "minimum_interval_not_finite"),
            ):
                SourcePolicy(minimum_interval_seconds=cast(float, value))
        with self.assertRaisesRegex(ValueError, "hard_limit_not_integer"):
            SourcePolicy(hard_limit=cast(int, True))
        with self.assertRaisesRegex(ValueError, "window_not_finite"):
            SourcePolicy(window_seconds=math.nan)
        with self.assertRaisesRegex(ValueError, "approval_reference_invalid"):
            SourcePolicy(approval_reference="review\nreference")

    def test_environment_requires_exact_enable_phrase_and_reference(self) -> None:
        values = _valid_environment()
        values["REDDIT_API_LIVE_ENABLED"] = "true"
        with self.assertRaisesRegex(ConfigurationError, "live_access_not_explicitly_enabled"):
            RuntimeConfig.from_environment(values)

        values = _valid_environment()
        del values["REDDIT_APPROVAL_REFERENCE"]
        with self.assertRaisesRegex(ConfigurationError, "missing_reddit_approval_reference"):
            RuntimeConfig.from_environment(values)

    def test_valid_environment_builds_live_policy_without_repr_secrets(self) -> None:
        values = _valid_environment()
        config = RuntimeConfig.from_environment(values)
        config.policy.assert_live_allowed()
        rendered = repr(config)
        self.assertNotIn(values["REDDIT_CLIENT_SECRET"], rendered)
        self.assertNotIn(values["REDDIT_AUTHOR_HMAC_KEY_HEX"], rendered)

    def test_hmac_key_must_be_at_least_32_bytes(self) -> None:
        values = _valid_environment()
        values["REDDIT_AUTHOR_HMAC_KEY_HEX"] = "ab" * 31
        with self.assertRaisesRegex(ConfigurationError, "author_hmac_key_too_short"):
            RuntimeConfig.from_environment(values)

    def test_environment_rejects_control_characters_in_forwarded_values(self) -> None:
        for name in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USER_AGENT"):
            with self.subTest(name=name):
                values = _valid_environment()
                values[name] = f"{values[name]}\r\nInjected: value"
                with self.assertRaisesRegex(
                    ConfigurationError,
                    f"{name.lower()}_contains_control_character",
                ):
                    RuntimeConfig.from_environment(values)


class PersistentModelInvariantTests(unittest.TestCase):
    def test_observation_requires_digest_enum_and_numeric_invariants(self) -> None:
        observation = _valid_observation()
        with self.assertRaisesRegex(ValueError, "source_key_invalid"):
            replace(observation, source_key="not-a-lowercase-hex-digest")
        with self.assertRaisesRegex(ValueError, "object_type_invalid"):
            replace(observation, object_type=cast(ObjectType, "submission"))
        with self.assertRaisesRegex(ValueError, "score_not_integer"):
            replace(observation, score=True)
        with self.assertRaisesRegex(ValueError, "comment_count_out_of_bounds"):
            replace(observation, comment_count=-1)

    def test_observation_requires_canonical_tickers(self) -> None:
        observation = _valid_observation()
        with self.assertRaisesRegex(ValueError, "tickers_invalid"):
            replace(observation, tickers=("zzqq",))
        with self.assertRaisesRegex(ValueError, "tickers_not_canonical"):
            replace(observation, tickers=("ZZQQ", "ZZQQ"))
        with self.assertRaisesRegex(ValueError, "tickers_not_canonical"):
            replace(observation, tickers=("ZZQQ", "AA"))

    def test_observation_enforces_timestamp_order_with_bounded_clock_skew(self) -> None:
        observation = _valid_observation()
        replace(
            observation,
            updated_at=observation.observed_at + MAX_SOURCE_CLOCK_SKEW,
        )
        with self.assertRaisesRegex(ValueError, "updated_before_published"):
            replace(observation, updated_at=observation.published_at - timedelta(microseconds=1))
        with self.assertRaisesRegex(ValueError, "observed_before_updated"):
            replace(
                observation,
                updated_at=(
                    observation.observed_at + MAX_SOURCE_CLOCK_SKEW + timedelta(microseconds=1)
                ),
            )
        with self.assertRaisesRegex(ValueError, "published_at_not_timezone_aware"):
            replace(observation, published_at=observation.published_at.replace(tzinfo=None))

    def test_tombstone_enforces_digest_and_timestamp_invariants(self) -> None:
        tombstone = DeletionTombstone(
            source_key="a" * 64,
            last_source_timestamp=NOW + MAX_SOURCE_CLOCK_SKEW,
            observed_at=NOW,
        )
        with self.assertRaisesRegex(ValueError, "source_key_invalid"):
            replace(tombstone, source_key="A" * 64)
        with self.assertRaisesRegex(ValueError, "observed_before_last_source_timestamp"):
            replace(
                tombstone,
                last_source_timestamp=(
                    tombstone.observed_at + MAX_SOURCE_CLOCK_SKEW + timedelta(microseconds=1)
                ),
            )


def _valid_environment() -> dict[str, str]:
    return {
        "REDDIT_API_LIVE_ENABLED": "I_HAVE_WRITTEN_APPROVAL",
        "REDDIT_APPROVAL_REFERENCE": "synthetic-review-reference",
        "REDDIT_CLIENT_ID": "c" * 16,
        "REDDIT_CLIENT_SECRET": "s" * 32,
        "REDDIT_USER_AGENT": "market-attention-research/0.2 by synthetic-reviewer",
        "REDDIT_AUTHOR_HMAC_KEY_HEX": "ab" * 32,
    }


def _valid_observation() -> MinimizedObservation:
    return MinimizedObservation(
        source_key="a" * 64,
        thread_key="b" * 64,
        object_type="post",
        channel_key="c" * 64,
        revision_key="d" * 64,
        published_at=NOW - timedelta(hours=1),
        updated_at=NOW,
        observed_at=NOW,
        author_key="e" * 64,
        tickers=("ZZQQ",),
        score=3,
        comment_count=2,
    )


if __name__ == "__main__":
    unittest.main()
