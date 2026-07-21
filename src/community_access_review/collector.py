"""Bounded collection orchestration with preflight and atomic persistence."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from community_access_review.minimize import (
    minimize_listing,
    validate_minimization_preflight,
)
from community_access_review.models import DeletionTombstone, MinimizedRecord
from community_access_review.policy import APPROVED_SUBREDDITS, SourcePolicy, Stream
from community_access_review.store import ApplyOutcome, MinimizedStore


class ListingTransport(Protocol):
    def read_listing(
        self,
        *,
        subreddit: str,
        stream: Stream,
        after: str | None = None,
    ) -> Mapping[str, object]: ...


@dataclass(frozen=True, slots=True)
class CollectionSummary:
    request_count: int
    observation_count: int
    tombstone_count: int
    applied_observation_count: int
    applied_tombstone_count: int
    stale_observation_count: int
    stale_tombstone_count: int
    blocked_reingestion_count: int


class Collector:
    def __init__(
        self,
        *,
        transport: ListingTransport,
        store: MinimizedStore,
        policy: SourcePolicy,
        author_hmac_key: bytes,
        allowed_symbols: frozenset[str],
    ) -> None:
        self._transport = transport
        self._store = store
        self._policy = policy
        self._author_hmac_key = author_hmac_key
        self._allowed_symbols = allowed_symbols

    def run_once(self, *, observed_at: datetime | None = None) -> CollectionSummary:
        """Fetch one bounded page per source, then commit the run as one batch."""

        self._policy.assert_live_allowed()
        collected_at = datetime.now(tz=UTC) if observed_at is None else observed_at
        streams: tuple[Stream, ...] = ("posts", "comments")

        for subreddit in APPROVED_SUBREDDITS:
            for stream in streams:
                validate_minimization_preflight(
                    expected_subreddit=subreddit,
                    expected_stream=stream,
                    observed_at=collected_at,
                    author_hmac_key=self._author_hmac_key,
                    allowed_symbols=self._allowed_symbols,
                    policy=self._policy,
                )

        requests = 0
        records: list[MinimizedRecord] = []
        for subreddit in APPROVED_SUBREDDITS:
            for stream in streams:
                document = self._transport.read_listing(
                    subreddit=subreddit,
                    stream=stream,
                )
                requests += 1
                records.extend(
                    minimize_listing(
                        document,
                        expected_subreddit=subreddit,
                        expected_stream=stream,
                        observed_at=collected_at,
                        author_hmac_key=self._author_hmac_key,
                        allowed_symbols=self._allowed_symbols,
                        policy=self._policy,
                    )
                )

        observations = sum(not isinstance(record, DeletionTombstone) for record in records)
        tombstones = len(records) - observations
        applied = self._store.apply_batch(records)
        return CollectionSummary(
            request_count=requests,
            observation_count=observations,
            tombstone_count=tombstones,
            applied_observation_count=applied.count(ApplyOutcome.OBSERVATION_APPLIED),
            applied_tombstone_count=applied.count(ApplyOutcome.TOMBSTONE_APPLIED),
            stale_observation_count=applied.count(ApplyOutcome.STALE_OBSERVATION_IGNORED),
            stale_tombstone_count=applied.count(ApplyOutcome.STALE_TOMBSTONE_IGNORED),
            blocked_reingestion_count=applied.count(ApplyOutcome.OBSERVATION_BLOCKED_BY_DELETION),
        )
